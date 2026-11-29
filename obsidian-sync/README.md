# Obsidian Headless Sync sidecar

Runs the official [`obsidian-headless`](https://www.npmjs.com/package/obsidian-headless)
CLI (`ob`) headless, beside the `mcp` service, so **Obsidian Sync** keeps human
devices (phone, desktop) in step while the headless host serves MCP and commits
the vault working tree to git.

The sidecar is **opt-in** via the Compose `obsidian` profile. A plain
`docker compose up` runs only `mcp`; the sidecar starts only with
`--profile obsidian`.

- Image: `obsidian-sync/Dockerfile` (`node:22-bookworm-slim`, `obsidian-headless@0.0.14`).
- It mounts the **same** vault working tree as `mcp` (`${VAULT_HOST_PATH}:${VAULT_PATH}`),
  so a device edit synced down by `ob` lands on disk and the git-sync worker's
  sweep commits it.
- It persists `ob`'s config + sync state on the named volume
  `config`, mounted at `ob`'s config dir
  **`/home/ob/.config/obsidian-headless`** (credentials and the per-vault
  `state.db` live there).

## One-time bootstrap (operator step)

> **Login requires a real Obsidian account** (email/password, plus MFA if your
> account has it, and your end-to-end encryption password). This is **not**
> automated — an operator runs it once. The credentials and sync state are
> written into the `config` named volume and reused on every subsequent start;
> nothing is baked into the image.

The image carries a `bootstrap` command and an entry point that decides what to
run on start:

| On start | Behaviour |
|---|---|
| `bootstrap` arg / `BOOTSTRAP=1` | runs the interactive bootstrap |
| Already bootstrapped | `ob sync --path $VAULT_PATH --continuous` (normal) |
| Not bootstrapped | prints instructions, then polls for config — no crash-loop. Once you bootstrap, continuous sync auto-starts (no restart). |

Bootstrap is always **explicit** (the entry point never auto-starts it on a
detected TTY — compose's `tty: true` would make it hang at the login prompt with
nobody attached). It's a single command, with the volumes already mounted.

**Against a running (idle) sidecar** — the common case after `up -d`:

```bash
docker exec -it <container> bootstrap     # e.g. <stack>-sync
```

**Or as a one-off** before the sidecar is up:

```bash
docker compose --profile obsidian run --rm obsidian-sync bootstrap
```

`bootstrap` walks you through `ob login` → `ob sync-list-remote` (pick the vault
id/name) → `ob sync-setup` (prompts for the e2e password, hidden) → a status
check. You can also force it with `BOOTSTRAP=1`, or run any `ob` subcommand
directly (the entry point passes an explicit command through verbatim), e.g.
`docker compose run --rm obsidian-sync ob sync-status --path /vault`.

## Run the sidecar

Start the sidecar — the entry point detects existing config and runs continuous
sync, or idles and polls until you bootstrap:

```bash
docker compose --profile obsidian up -d
```

Effective command once bootstrapped:

```
ob sync --path /vault --continuous
```

`restart: unless-stopped` keeps it running. Until the bootstrap is done a
headless start idles with instructions (and reports unhealthy via the image
HEALTHCHECK) rather than crash-looping; after a successful bootstrap it stays up
and keeps the vault in step with Obsidian Sync.

> **Bootstrapping a running idle container auto-starts sync — no restart.** The
> idle entry point checks every `SYNC_POLL_INTERVAL` seconds (default `5`) for a
> completed bootstrap; once `docker exec … bootstrap` finishes `sync-setup`, the
> next poll picks it up and starts continuous sync in place. Set `SYNC_POLL_INTERVAL` to
> tune the cadence. (An explicit restart still works and is harmless.)

## Health

The image `HEALTHCHECK` asserts that sync is **currently progressing**, not just
that the sidecar was set up. In continuous mode `ob` appends a `Fully synced`
line to its per-vault `sync.log` every 30s, so the check reads that file's mtime
(never its contents) and fails once it is older than `SYNC_STALE_AFTER` seconds:

| | |
|---|---|
| Signal | newest `$CONFIG_DIR/sync/*/sync.log` mtime |
| Window | `SYNC_STALE_AFTER`, default `180` (six missed 30s beats) |
| Cadence | `--interval=30s --retries=3`, so unhealthy lands ~180-270s after the last write |
| Start period | `120s`, covering boot and the first log write |

An un-bootstrapped sidecar has no `sync.log` and so still reports unhealthy,
which is what the previous config-directory check signalled. A one-off
`bootstrap` or passthrough (`… run --rm obsidian-sync sh`) container runs no
sync session and will also read unhealthy — expected, and harmless on a
short-lived container.

Check it directly:

```bash
docker exec <container> healthcheck          # prints the age, exits 0 / 1
docker inspect --format '{{json .State.Health}}' <container>
```

`healthcheck` only reads a file's mtime. It makes no network call, so running
it by hand never sends a heartbeat.

## Heartbeat

Container health goes no further than Docker. To get the same verdict to
something that can alert, set `SYNC_HEARTBEAT_URL` in `.env` to the URL of a
push-style monitor (Uptime Kuma, Healthchecks.io and the like):

```bash
# .env
SYNC_HEARTBEAT_URL=https://monitor.example.com/api/push/<token>
NESTED_SYNC_HEARTBEAT_URL=https://monitor.example.com/api/push/<other-token>   # nested sidecar
```

The image `HEALTHCHECK` runs `report`, which runs `healthcheck`, keeps its
output and exit code, and sends one GET to the URL each time the check passes:
every 30s while sync is fresh. When sync stalls the pings stop, and the monitor
alerts on the silence. Set the monitor to expect a ping every **90s**.

| | |
|---|---|
| Ping sent | each passing healthcheck (30s), from `report` |
| No ping | stale or missing `sync.log`, stopped container, dead host |
| Time to alert | `SYNC_STALE_AFTER` (180s) plus the monitor's interval |
| Disabled | `SYNC_HEARTBEAT_URL` unset or empty (the default) |

- **One monitor per sidecar.** The nested sidecar reads
  `NESTED_SYNC_HEARTBEAT_URL` and never the main sidecar's URL. Two clients
  pinging one monitor would let either keep it green.
- **An un-bootstrapped sidecar never pings**, so its monitor reads down until
  you bootstrap.
- **A failed ping never changes container health.** It adds one line to the
  health output, naming the host and the error only (`heartbeat: to
  monitor.example.com failed: ECONNREFUSED`), visible with `docker inspect`
  as above, not in `docker logs`. The URL is never printed: its path is the
  secret.
- **No redirects are followed**, and the ping gives up after 5s. A 3xx counts
  as a failure, so use the monitor's final URL.
- **The container must reach the URL.** A public hostname behind an
  authenticating proxy rejects the pings; use an address that skips the proxy.
- The URL is not checked at start. A typo shows as a failure line and a monitor
  that never goes green; it does not stop sync.

Test the wiring without waiting for the next check:

```bash
docker exec <container> heartbeat-ping       # sends one ping; exits 0 / 1, or 2 with no URL
```

### Why not a liveness probe

This check exists because of a real three-day outage. `ob` lost its connection,
logged `Connecting...`, and never reconnected — while staying **alive and
sleeping with zero open sockets**. Everything that looked at the process or its
config kept reporting healthy, and `restart: unless-stopped` never fired,
because the policy acts on a process that *exits* and this one never did. The
local file watcher carried on recording changes the whole time, so the vault
quietly diverged from every device.

The `obsidian-headless` pin was raised to `0.0.14` to fix that specific wedge
(upstream `0.0.13`: "Fix WebSocket sometimes can get stuck in CONNECTING state
indefinitely"), but the missing *signal* is the durable problem, hence this
check.

> **Detection is not recovery.** An unhealthy container is not restarted by
> Docker or Compose, and the heartbeat only tells a monitor. To act on a stall
> automatically you need an orchestrator watching container health, Swarm, or
> an external supervisor.

## Re-bootstrap (switch account or redo)

The config volume is sticky, so the entry point keeps using whatever account is
already there. To start over — wrong account, or rotating accounts — run
`bootstrap` with `--reset`:

```bash
docker exec -it <container> bootstrap --reset     # e.g. <stack>-sync
```

`--reset` confirms first (it's destructive — it discards the stored login and
sync state under `CONFIG_DIR`), then wipes that config and falls straight through
to the normal `ob login` → `sync-setup` → status flow, so you can point the
sidecar at a different account/vault. Because the running idle entry point polls
for config, continuous sync auto-starts for the new account once the fresh
bootstrap completes — no manual restart.

(`ob logout` alone won't necessarily clear a configured vault's sync link, so the
directory wipe is the reliable reset; `--reset` guards the path so it can never
run against `/` or an empty value.)

## `ob` command reference (captured from `obsidian-headless@0.0.14`)

```
login           Login to Obsidian account or display login status
logout          Logout from Obsidian account
sync-list-remote  List available remote vaults
sync-list-local   List locally configured vaults
sync-create-remote  Create a new remote vault
sync-setup      Setup sync from a local path to a remote vault
sync-config     Change sync configuration for a vault
sync-status     Show sync status for a vault
sync-unlink     Disconnect a vault from sync and remove stored credentials
sync            Sync a vault (--continuous for long-running mode)
```

Most commands also accept `--json` (added in `0.0.14`); `sync-status` reports
static configuration only, not live connection state.

## Nested sidecar (one folder, its own remote)

`obsidian-sync-nested` is an optional second Sync client for **one folder** of
the vault, synced to a **separate** remote vault. Use it to share a folder with
people who must not see the rest of the vault: they open the second remote, and
this sidecar keeps the folder and that remote in step. The main sidecar still
syncs the whole vault, folder included.

```bash
# .env: NESTED_SYNC_SUBPATH=Team   (folder path relative to the vault root)
docker compose --profile nested up -d   # selects the main sidecar too
docker exec -it <stack>-obsidian-sync-nested-1 bootstrap   # pick the folder's remote
```

- Same image, own config volume (`nested_config`), so the two clients never
  share login or sync state. `ob` keeps its lock at `<folder>/.obsidian/`,
  and the main client skips nested dot-folders, so neither sees the other's
  plumbing.
- Settings sync is off for the nested client by default: `.obsidian` belongs to
  the outer vault. Set `NESTED_SYNC_CONFIGS` if the folder's remote should carry
  its own settings.
- It starts after the main sidecar (`depends_on`). That orders start-up only;
  it does not wait for the main client to finish a first pull.
- `nested-guard` refuses to start (or bootstrap) unless `VAULT_PATH` is an
  existing folder strictly inside the vault, so an empty `NESTED_SYNC_SUBPATH`
  can never point a second client at the whole vault. Create the folder first.
- Tested with `obsidian-headless` 0.0.14: edits, renames, moves across the
  folder boundary, a 200-file burst and a 10-minute outage all converged with
  nothing lost and no ping-pong. Two saves to the same note in the same instant
  can lose one, exactly as plain Sync does without the nested client.

### Sync settings

For either sidecar. `SYNC_CONFIGS` and `SYNC_FILE_TYPES` are applied on every
sync start (and by `bootstrap`), so a changed value takes effect on restart.

| Variable | Effect |
|---|---|
| `SYNC_DEVICE_NAME` | Device name in Sync version history (default `headless`; read by `bootstrap` only) |
| `SYNC_CONFIGS` | If set, passed to `ob sync-config --configs` (empty = no settings sync) |
| `SYNC_FILE_TYPES` | If set, passed to `ob sync-config --file-types` (empty = no attachments) |
| `SYNC_HEARTBEAT_URL` | If non-empty, pinged after each passing healthcheck. See [Heartbeat](#heartbeat) |

Set them in `.env`. Each sidecar has its own:

| In `.env` | Reaches | When unset |
|---|---|---|
| `SYNC_CONFIGS`, `SYNC_FILE_TYPES` | main sidecar | not passed; `ob`'s current values stay |
| `NESTED_SYNC_CONFIGS` | nested sidecar, as `SYNC_CONFIGS` | empty: settings sync off |
| `NESTED_SYNC_FILE_TYPES` | nested sidecar, as `SYNC_FILE_TYPES` | `image,audio,video,pdf`, `ob`'s default |
| `SYNC_HEARTBEAT_URL` | main sidecar | not passed; no heartbeat |
| `NESTED_SYNC_HEARTBEAT_URL` | nested sidecar, as `SYNC_HEARTBEAT_URL` | empty: no heartbeat |

An empty value is a value: `SYNC_FILE_TYPES=` in `.env` clears the list. Leave a
line out, or commented, to leave the setting alone. The heartbeat URLs are the
exception: empty and unset both mean no heartbeat.
