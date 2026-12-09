# obsidian-git-sync-mcp

A dockerised, self-hostable host that runs an Obsidian vault headlessly and
serves it to MCP clients, with pluggable sync (git first).

It writes the vault filesystem directly, through the upstream
[`obsidian-web-mcp`](https://github.com/jimprosser/obsidian-web-mcp) server, so
it is headless, containerisable, and sync-agnostic. That is the difference from
the common Obsidian MCP servers that drive the Obsidian desktop app via its
Local REST API plugin: those need a running desktop, a GUI session, and the
plugin. This one needs none of that — it serves a vault on disk, mirrors history
to git as a backup and audit trail, and (optionally) keeps human devices in step
via Obsidian Sync.

## Architecture

The process is the upstream `obsidian-web-mcp` server with an in-process
`GitSyncExtension` loaded through its extension seam (`serve([ext])`). The
extension classifies vault changes into two event streams and funnels them to a
single git worker:

- **MCP writes** — files the upstream server writes on behalf of an MCP client,
  committed with `mcp:` messages.
- **Sweeps** — a `.md` change watcher plus a periodic timer that walks the whole
  tree (catching attachments and canvas the `.md` watcher cannot see), committed
  with `sync:` messages.

One git worker thread performs all git work: stage, commit, then a debounced
local-wins rebase and push. MCP-written files can optionally have their
frontmatter timestamp stamped before commit.

The Docker stack is two containers: an always-on `mcp` service, and an optional
`obsidian-sync` sidecar (opt-in via a Compose profile) that runs Obsidian
Headless Sync against the same vault working tree.

## Quickstart

This boots the `mcp` service with git sync **disabled** — no git working tree
required yet. Enabling sync needs a bootstrapped vault repo (see below).

```bash
cp .env.example .env
# Edit .env: set VAULT_HOST_PATH (host path to your vault), VAULT_PATH
# (its path inside the container), and a strong VAULT_MCP_TOKEN.
docker compose up -d            # mcp service only
```

Copied as-is, git sync is **disabled** — a safe, bootable no-op. Before turning it
on, bootstrap the vault git repo (next section).

Every variable is annotated in [`.env.example`](.env.example), the configuration
source of truth.

## Git repo bootstrap

The worker commits against an existing git working tree — it never runs `git
init` or `git clone` for you. And startup is **fail-closed**: with
`VAULT_GIT_ENABLED=true`, the `mcp` container *refuses to boot* if `VAULT_PATH`
is not a git working tree, or if `VAULT_GIT_REMOTE` names a remote the tree does
not have. So you must seed the repo **before** enabling git sync.

`VAULT_HOST_PATH` can be any host path — `./vault`, `/srv/obsidian/vault`, a
deployment run directory. Whatever you set, that is where you clone.

**1. Clone your vault into `VAULT_HOST_PATH` on the host:**

```bash
git clone <your-vault-remote> ./vault   # match VAULT_HOST_PATH
```

**2. Give the vault a push credential** — pick one:

- **`VAULT_GIT_TOKEN` (recommended).** Set the token as a single env var; a
  credential helper hands it to git at push time, so it is **never written to the
  vault's `.git/config` and never appears on a git command line**. Use a tokenless
  remote URL; rotate by changing the one value and redeploying.

  ```bash
  git -C ./vault remote set-url origin https://github.com/<org>/<repo>.git
  # then in .env:
  VAULT_GIT_TOKEN=<TOKEN>
  ```

- **SSH deploy key.** Put the key at `./secrets/deploy_key` (`chmod 600`), set an
  SSH remote, and uncomment the key mount + `GIT_SSH_COMMAND` in
  [`docker-compose.yml`](docker-compose.yml).

  ```bash
  git -C ./vault remote set-url origin git@github.com:<org>/<repo>.git
  ```

- **Token embedded in the https remote (discouraged).** Writes the token in
  plaintext into the vault's `.git/config` on the volume, where anything that
  echoes the remote leaks it and rotation means editing a file inside the volume.
  Prefer `VAULT_GIT_TOKEN`.

  ```bash
  git -C ./vault remote set-url origin \
    https://x-access-token:<TOKEN>@github.com/<org>/<repo>.git
  ```

**3. Give the worker a commit identity.** Git refuses to commit without one, so
without an identity *every* commit fails (you'll see `git-worker sweep commit
failed (rc=128)` and nothing is committed or pushed). Either set
`VAULT_GIT_GIT_AUTHOR_NAME` + `VAULT_GIT_GIT_AUTHOR_EMAIL` in `.env`, or configure
`user.name`/`user.email` in the vault's own git config.

**4. Enable git sync** in `.env` and (re)deploy:

```bash
VAULT_GIT_ENABLED=true
VAULT_GIT_REMOTE=origin     # or leave empty for commit-only (local backup, never pushes)
```

```bash
docker compose up -d
```

> **Ordering with the obsidian-sync sidecar:** bootstrap the git tree *first* (it
> establishes the working tree + remote), then run the one-time `ob` bootstrap
> against the same `/vault` (see [`obsidian-sync/README.md`](obsidian-sync/README.md)).
> And set the **push credential before** the sidecar first syncs content down —
> otherwise the initial (large) push fails and commits pile up retrying locally.

### Named volumes (orchestrators)

The steps above assume `VAULT_HOST_PATH` is a host directory you clone into. If
instead the vault is a **Docker named volume** (e.g. a Komodo/Compose stack with
`volumes: [vault]`), you can't clone on the host — and a fresh named volume mounts
**root-owned**, so the container's non-root user (uid 10001) can't commit. Seed it
with a one-off container that clones *and* fixes ownership:

```bash
docker run --rm -v <stack>_vault:/vault <mcp-image> \
  sh -c 'git clone https://x-access-token:<TOKEN>@github.com/<org>/<repo>.git /vault \
         && git -C /vault remote set-url origin https://github.com/<org>/<repo>.git \
         && chown -R 10001:10001 /vault'
```

The `remote set-url` resets the remote to a tokenless URL so the one-off clone
token does not persist in the volume's `.git/config`; set `VAULT_GIT_TOKEN` for
the ongoing pushes. Then enable git sync and deploy as above. (The `obsidian-sync` image avoids this for
its own `config` volume by pre-creating the dir — the vault volume has no such fix.)

`docker-compose.yml` declares this as the `vault` named volume; set
`VAULT_HOST_PATH` to a bare name (no `/`, e.g. `vault`) to select it instead of
a host path.

## Configuration

### Upstream server (`VAULT_*`)

These belong to the upstream `obsidian-web-mcp` server; the deployment needs
them.

| Variable | Default | Meaning |
|---|---|---|
| `VAULT_PATH` | `/vault` | Path to the vault git working tree **inside the container**. |
| `VAULT_HOST_PATH` | `./vault` | Host path mapped to `VAULT_PATH` (Compose-only). |
| `VAULT_MCP_TOKEN` | — | Bearer token MCP clients must present. Required; set a strong random value. |
| `VAULT_MCP_PORT` | `8420` | Port the MCP transport listens on (and the port Compose publishes). |
| `VAULT_MCP_HOST` | `0.0.0.0` | Bind address. Must bind all interfaces inside a container to be reachable. |
| `VAULT_MCP_ALLOWED_HOSTS` | — | Extra hostnames allowed through DNS-rebinding protection (comma-separated). Add your proxy/tunnel hostname. |
| `VAULT_MCP_PUBLIC_URL` | — | Canonical public origin advertised in OAuth discovery and auth challenges. Empty = derive per request. |
| `VAULT_MCP_HEARTBEAT_URL` | — | Optional http(s) URL the upstream server pings while its process is alive. Empty = disabled. See [Monitoring](#monitoring). |
| `VAULT_MCP_HEARTBEAT_INTERVAL` | `60` | Seconds between those pings. Positive integer. |
| `VAULT_OAUTH_*` | see `.env.example` | Optional OAuth (client id/secret, login gate, redirect URIs) for the Claude app browser integration. |

### Additional extensions (`VAULT_MCP_EXTENSIONS`)

| Variable | Default | Meaning |
|---|---|---|
| `VAULT_MCP_EXTENSIONS` | _(empty)_ | Extra extensions to load alongside git-sync, comma-separated as `module.path:ClassName`. Empty = git-sync only. |

Upstream's extension seam gives each extension its own entry point calling
`serve([YourExtension()])`, with no way to run two. This variable is that
composition point: the named extensions are appended **after**
`GitSyncExtension` in a single `serve()` call, in declaration order, so
git-sync's hooks always run first.

> **Trust model — read this.** A declared extension is **fully-trusted,
> in-process code** running with the server's full privileges: it can read the
> bearer token and OAuth secrets from the environment, read/write the vault, and
> mutate any route. This is **not a sandbox** — load only extensions you wrote or
> trust, exactly as you would any dependency.

Loading is **explicit opt-in**. An extension loads only if it is named here;
there is no entry-point group, no installed-package scan, and no filesystem
discovery, so nothing loads merely because it is installed. Installing a package
is not consent to run it with those privileges.

A bad entry — malformed, an unimportable module, a missing attribute, or a target
that is not an `Extension` subclass — **fails closed at startup**, naming the
offending entry. One bad entry rejects the whole list rather than loading half of
it, so the server never runs missing an extension you asked for.

To compose your own deployment without changing this repo, build on the published
image:

```dockerfile
FROM ghcr.io/jjsmackay/obsidian-mcp:latest
RUN pip install --no-cache-dir my-extension-package
ENV VAULT_MCP_EXTENSIONS=my_pkg.extension:MyExtension
```

If you build from this repo's Compose file instead, add the package at build
time with `MCP_EXTRA_PACKAGES` in `.env`, then rebuild:

| Variable | Default | Meaning |
|---|---|---|
| `MCP_EXTRA_PACKAGES` | _(empty)_ | Extra Python packages for the `mcp` image: a space-separated list of requirement specifiers, with no spaces inside each one. Empty = the image as published. |
| `MCP_EXTRA_PACKAGES_GIT_TOKEN` | _(empty)_ | Token for packages in a private GitHub repository. Passed to the build as a secret; not kept in the image. |

```bash
# .env
MCP_EXTRA_PACKAGES=my-pkg@git+https://github.com/org/repo@<commit-sha>
VAULT_MCP_EXTENSIONS=my_pkg.extension:MyExtension
```

```bash
docker compose build mcp && docker compose up -d
```

Pin what you install to a version or a commit. Installing a package loads
nothing; the extension still has to be named in `VAULT_MCP_EXTENSIONS`. A
token set in `.env` is also visible inside the running container, since the
service reads `.env` as its `env_file`; export it in the shell that runs the
build if that matters to you. Outside Compose, the same thing is
`docker build --build-arg EXTRA_PACKAGES=... --secret id=extra_packages_git_token,env=TOKEN .`

### Git-sync extension (`VAULT_GIT_*`)

Disabled by default. Set `VAULT_GIT_ENABLED` truthy to turn the extension
on, then review the rest.

| Variable | Default | Meaning |
|---|---|---|
| `VAULT_GIT_ENABLED` | _(empty / off)_ | Master switch. `true`/`1`/`yes`/`on` enables; anything else disables. |
| `VAULT_GIT_SWEEP_INTERVAL` | `60` | Seconds between periodic full-tree sweeps. Positive integer. |
| `VAULT_GIT_REMOTE` | `origin` | Remote to push to. Empty = commit-only (local backup, never pushes). |
| `VAULT_GIT_BRANCH` | _(empty)_ | Branch to push. Empty = the working tree's current branch. |
| `VAULT_GIT_TOKEN` | _(empty)_ | HTTPS push credential, supplied to git at push time by a credential helper (never written to `.git/config`, never on a command line). Required for a tokenless HTTPS remote — startup fails closed without it; not needed for SSH or an embedded-credential URL. |
| `VAULT_GIT_PUSH_DEBOUNCE` | `10` | Seconds the event queue must be quiet before the worker pushes batched commits. Positive number. |
| `VAULT_GIT_PUSH_MAX_INTERVAL` | `300` | Upper bound (seconds) on time since last push, so sustained activity still pushes periodically. Positive number. |
| `VAULT_GIT_PUSH_STALE_AFTER` | `0` | Seconds of continuous push failure before the `mcp` healthcheck fails. `0` = off. See [Monitoring](#monitoring). Non-negative integer. |
| `VAULT_GIT_GIT_AUTHOR_NAME` | _(empty)_ | Commit author name. Empty = git's configured identity. |
| `VAULT_GIT_GIT_AUTHOR_EMAIL` | _(empty)_ | Commit author email. Empty = git's configured identity. |
| `VAULT_GIT_STAMP` | _(empty / on)_ | Frontmatter timestamp stamping. On by default; a falsey value (`0`/`false`/`no`/`off`) commits MCP-written files unstamped. |
| `VAULT_GIT_HEARTBEAT_URL` | _(empty)_ | Optional http(s) URL pinged when a push cycle ends with nothing owed to the remote and the worker is not degraded. Empty = disabled; never fires in commit-only mode. See [Monitoring](#monitoring). |
| `VAULT_GIT_HEARTBEAT_INTERVAL` | `60` | Minimum seconds between those pings. A floor, not the monitor's interval. Positive integer. |

## Obsidian Sync sidecar

The sidecars' own settings (`SYNC_*`, `NESTED_SYNC_*`), including their
heartbeat URLs, are documented in
[`obsidian-sync/README.md`](obsidian-sync/README.md).

The optional `obsidian-sync` sidecar runs Obsidian Headless Sync against the
same vault working tree, so a device edit synced down lands on disk where the
git-sync sweep commits it. It is opt-in via the Compose `obsidian` profile
(`docker compose --profile obsidian up -d`) and needs a one-time interactive
bootstrap that requires a real Obsidian account login. See
[`obsidian-sync/README.md`](obsidian-sync/README.md) for the bootstrap.

## Exposure

Compose publishes **only** the MCP port; nothing else is exposed to the host. No
tunnel is baked into the project. For remote access, put a reverse proxy,
Cloudflare Tunnel, or Tailscale in front of the published port, then:

- add the public hostname to `VAULT_MCP_ALLOWED_HOSTS` (so DNS-rebinding
  protection lets it through), and
- set `VAULT_MCP_PUBLIC_URL` to the canonical public origin (so OAuth discovery
  and auth challenges are pinned against Host spoofing).

Do not expose the published port directly to the internet.

## Monitoring

Five independent layers, each answering a different question. The two
healthchecks report into Docker. The three heartbeats are outbound pings to a
push-style monitor (Uptime Kuma, Healthchecks.io and the like), which alerts
when the pings stop, so they also catch a dead container or host.

- **mcp container healthcheck** — the image `HEALTHCHECK`
  (`obsidian-git-sync-healthcheck`), so `docker compose ps` reports health.
  Answers: is the port accepting connections? Optionally also: have pushes been
  failing for too long? (see below)
- **Sidecar sync-freshness healthcheck** — the `obsidian-sync` image's
  `HEALTHCHECK`, asserting that `ob`'s sync log has been written recently.
  Answers: is Obsidian Sync actually still syncing? A liveness probe cannot
  answer this: a wedged `ob` keeps its process alive. Window:
  `SYNC_STALE_AFTER`, default 180s. See `obsidian-sync/README.md`.
- **Upstream liveness heartbeat** (`VAULT_MCP_HEARTBEAT_URL`) — the upstream
  server's outbound liveness ping. Answers: is the server process alive?
- **Git-sync heartbeat** (`VAULT_GIT_HEARTBEAT_URL`) — fired by the worker
  each time a push cycle ends with nothing owed to the remote, whether it just
  pushed or had nothing to push. Answers: is git sync working, and is the
  remote up to date? (Never fires in commit-only mode.) This is the recommended
  way to catch a push outage.
- **Sidecar sync heartbeat** (`SYNC_HEARTBEAT_URL`, and
  `NESTED_SYNC_HEARTBEAT_URL` for the nested sidecar) — sent by the sidecar's
  healthcheck each time the freshness check passes. Same signal and same 30s
  cadence as the sidecar healthcheck: the healthcheck tells Docker, the
  heartbeat tells something outside the host. See `obsidian-sync/README.md`.

### Wiring a push monitor

Create one push monitor per heartbeat and put its URL in `.env`. All are
disabled until set.

| Heartbeat | Variable | A ping means | Silence means | Monitor interval |
|---|---|---|---|---|
| Upstream liveness | `VAULT_MCP_HEARTBEAT_URL` | The server process is alive. Says nothing about git or Sync. | The process, container or host is down. | 120s (twice `VAULT_MCP_HEARTBEAT_INTERVAL`) |
| Git sync | `VAULT_GIT_HEARTBEAT_URL` | The worker is running, its last git work succeeded, and the remote has every commit. | The worker is dead, cannot stage or commit, or cannot push. The `mcp` logs say which. | 600s (twice `VAULT_GIT_PUSH_MAX_INTERVAL`) |
| Sidecar sync | `SYNC_HEARTBEAT_URL` | `ob` wrote its sync log within `SYNC_STALE_AFTER`. | Sync is wedged or stopped, the sidecar was never bootstrapped, or the host is down. | 90s (three 30s pings) |
| Nested sidecar sync | `NESTED_SYNC_HEARTBEAT_URL` | As above, for the nested client. | As above. | 90s |

"Monitor interval" is how long the monitor waits for a ping before it calls
the service down (Uptime Kuma's "Heartbeat Interval" on a push monitor).

- **The git-sync interval follows the push interval, not the heartbeat floor.**
  An idle worker pings about once per `VAULT_GIT_HEARTBEAT_INTERVAL` (60s). A
  worker under constant writes has commits waiting until its next push, up to
  `VAULT_GIT_PUSH_MAX_INTERVAL` (300s) away, and stays quiet until then. A
  monitor set to 60s would flap under load.
- **After a restart the git-sync heartbeat waits for a real push.** The worker
  always attempts a push first, so a container restarted while the remote is
  unreachable stays silent.
- **The container must be able to reach the URL.** A public hostname behind an
  authenticating proxy rejects the pings. Use an address that skips the proxy,
  such as the monitor's address on the Docker network or LAN.
- **A heartbeat URL is a secret.** The token is in the path, and anyone who has
  it can keep the monitor green. Keep it in `.env`, never in committed
  configuration. Failed pings log the host and error type only.
- A heartbeat that fails to send never affects sync or container health.

**Detection is not recovery.** Neither Docker nor Compose restarts a container
because it went unhealthy — `restart: unless-stopped` acts on a process that
*exits*, and a hung process never does. To turn an unhealthy verdict into a
restart you need something watching health: an orchestrator configured to act on
it, Swarm, or an external supervisor. The heartbeats do not change this:
they get the verdict to a monitor that can alert a person, and restart nothing.

### Push failures

A failed push logs git's own error (credentials in URLs redacted) at error
level, e.g. `git-worker push failed (rc=128; failing for 0s, 1 attempts):
remote: Invalid username or token.` Repeats of the same error drop to debug,
with an hourly warning while the streak lasts; a different error, and the
eventual recovery, each log once. After a restart the worker always attempts a
push, so commits a failed run left behind go out without waiting for a new edit.

To make a sustained outage visible in `docker compose ps` too, set
`VAULT_GIT_PUSH_STALE_AFTER` (e.g. `10800` for three hours). The healthcheck
then fails once pushes have failed continuously for that long, judged from a
record the worker keeps at `/tmp/obsidian-git-sync/push-state.json`. It is
**off by default** because some setups act on the `mcp` container's health:
Traefik stops routing to an unhealthy container, and Swarm or an autoheal
supervisor restarts it. A restart cannot fix a revoked credential, so either
reaction turns a backup outage into an MCP outage. Turn it on where health is
only reported, not acted on.

### Stale git locks

If git is killed mid-command (a host freeze, an OOM kill), it can leave a lock
file such as `.git/index.lock` behind. Every later `git add` then fails, and git
sync stops. While running, the worker never removes a lock; instead its failure
warning says `lock present: index.lock (age …)`. The fix happens at the **next
restart**: before the worker starts, the extension removes any lock older than
240s, provided no git process is running, and logs
`removed stale lock <name> (age …)`. A lock it keeps logs `left lock … in place`
with the reason. A removed-lock warning means an earlier git command was
interrupted, so check the host around that time. Stop the `mcp` container before
running git against the vault from the host: the container cannot see host
processes, so the age threshold is all that stands between a restart and your
live lock.

## Development

```bash
uv sync --extra dev
uv run --extra dev python -m pytest
```

This project consumes the upstream `obsidian-web-mcp` server and contributes
changes upstream rather than forking it. It loads through the upstream extension
seam (PR #57) and uses the write listener on the `feat/write-listener` branch
(PR #62); until that merges, the dependency is pinned to that git branch in
[`pyproject.toml`](pyproject.toml) and will be repinned to a released version
once it lands.

Development is spec-driven via [OpenSpec](https://github.com/Fission-AI/OpenSpec)
— proposals, designs, and specs live under `openspec/`. See
[CONTRIBUTING.md](CONTRIBUTING.md) for the change workflow and PR conventions.

## Licence

MIT — see [LICENSE](LICENSE).
