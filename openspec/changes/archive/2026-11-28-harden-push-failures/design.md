# Design

## Context

See proposal.md for the outage behind this change.

- `GitWorker._unpushed` starts `False` and is set only by a commit, so a push is
  never attempted after a restart until the next vault change.
- `_push_once` logs `push failed (rc=…)` and drops `GitResult.stderr`, which
  already holds git's message.
- Cycle health (`_degraded_rc`) covers stage and commit only. Push outcomes have
  no record anywhere outside the log.
- The `mcp` `HEALTHCHECK` is an inline `python -c` TCP probe. The healthcheck
  runs as a separate process in the container, so it can't see worker state in
  memory. Upstream reserves `/health`, and extension routes can't be
  auth-exempt, so an HTTP status route isn't available.
- The sidecar already solves the same problem with a freshness check on a file
  (`obsidian-sync/healthcheck.sh`). This design follows that pattern.

## Goals / Non-Goals

**Goals:**

- A restart retries any backlog without needing a vault edit.
- The log alone identifies the cause of a push failure, without leaking
  credentials or repeating the same line every few seconds.
- A sustained push outage turns the container unhealthy within a bounded time.

**Non-Goals:**

- Recovery. Docker doesn't restart unhealthy containers, and a bad credential
  needs a human anyway.
- Fetch-failure logging. Fetch failures are expected offline and the push that
  follows reports the real outcome.
- Putting stage/commit degradation (`_degraded_rc`) in the healthcheck. That's
  a separate signal and a separate decision.
- Changes to the heartbeat. It already pings only on a confirmed push, so it
  goes silent during an outage on its own.

## Decisions

### 1. Startup push: set `_unpushed = True` when a remote is configured

At construction, `_unpushed` starts as `bool(remote)`. The first quiet window
after startup then runs the normal fetch, rebase and push.

Alternative: count `git rev-list <remote>/<branch>..HEAD` at startup, as the
issue suggests. Rejected because it adds a git call outside the worker loop, or a
special first iteration, and depends on a remote-tracking ref that may be stale
or missing. An unconditional attempt is correct in every case. When nothing is
pending, it costs one fetch and one no-op push per start. That push also fires
the heartbeat, which is accurate: the remote is reachable and up to date.

### 2. Diagnostic: last 5 non-empty stderr lines, redacted, capped at 500 chars

A small pure function (`_push_diagnostic(stderr) -> str`) takes the last five
non-empty lines, joins them with ` | `, replaces URL userinfo with
`scheme://***@` (regex on `[a-z][a-z0-9+.-]*://[^/\s@]+@`), and truncates to 500
characters. Redaction runs before truncation, so a cut can't expose part of a
secret. git's own messages put the useful line last (`remote: Invalid username
or token`, `fatal: Authentication failed for …`), so the tail is the part to
keep.

The token normally reaches git through the env-reading credential helper and
never appears in a URL. Redaction covers remotes that embed credentials in the
URL, which `VAULT_GIT_REMOTE` doesn't prevent.

### 3. Streak logging lives in the worker, keyed on the diagnostic

The worker keeps `_push_streak`: the wall-clock start time (written to the state
file, and used for the logged duration so it stays right across a restart), the
attempt count, the last diagnostic, and the monotonic time of the last entry
logged above debug (`None` until this process has logged one, which makes the
first failure after a restart log at error). Log levels follow the spec. The reminder interval is
a module constant (3600 s), not configuration. This mirrors `_record_failure`'s
transition-not-repeat rule but keys on the diagnostic text rather than the rc,
because rc 128 covers almost every push failure.

A push cycle that times out (a hung fetch, rebase or push raises
`TimeoutExpired` out of `_push_once`) is recorded as a failure with code
`timeout`. Without that, a blackholed network would hang every cycle before the
push's own failure path and never start a streak. Any other exception out of the
cycle (git not executable, an `OSError` from the subprocess layer, a bug) is
recorded the same way with code `exception` and the exception's type and message
as the diagnostic. Its traceback rides on the streak's loud entries only, so a
persistent fault doesn't log a traceback on every retry.

The file handling (atomic write, read, clear) lives in a small stdlib-only
`push_state` module shared by the worker and the healthcheck. Durations reuse
`locks.format_age`, so lock ages and push ages read the same in the log.

### 4. Push-state record: a JSON file under `/tmp`, written on transitions

Path `/tmp/obsidian-git-sync/push-state.json`. The worker gets it as a
constructor argument so tests use a tmp dir. Contents:
`{"failing_since": <unix seconds>, "attempts": N, "last_error": "<diagnostic>"}`.

- Written on every failed push, so the attempt count and last error the
  healthcheck prints stay true. That's one small write per retry (every 10 s by
  default), and only during an outage. Deleted on a successful push. A missing
  file means not failing.
- Written atomically (temp file in the same directory, then `os.replace`), so
  the healthcheck never reads a half-written file.
- On startup the worker does not clear it, so `docker restart` keeps the
  streak. In commit-only mode it deletes the file at startup.
- Wall-clock time, because the reader is another process.
- A write or delete error is logged at warning and swallowed.

Outside the vault on purpose: inside it, the sweep would commit it, and Obsidian
Sync could ship it to devices. Inside `.git` was considered. It's never committed,
but it ties the healthcheck to resolving the git dir and survives container
recreation via the vault volume, so a long-fixed streak could come back. `/tmp`
is per-container: it survives a restart but not a recreate. After a recreate
the startup push (decision 1) re-detects a live outage within the debounce
window, and the three-hour clock starts again from there. That's acceptable.

### 5. Healthcheck: a stdlib-only console script

New entry point `obsidian-git-sync-healthcheck` (module
`obsidian_git_sync.healthcheck`) replaces the inline `python -c`:

1. TCP connect to `127.0.0.1:$VAULT_MCP_PORT` (the existing probe, moved here).
   Fail means exit 1.
2. If `VAULT_GIT_ENABLED` isn't true, `VAULT_GIT_REMOTE` is empty, or
   `VAULT_GIT_PUSH_STALE_AFTER` is `0`, exit 0.
3. Read the state file. Missing or unparsable means exit 0. Unparsable counts as
   healthy because a corrupt status file shouldn't take down a working server,
   and the worker rewrites it on the next transition.
4. If `now - failing_since >= threshold`, print the duration, threshold, attempts
   and `last_error`, then exit 1. Otherwise print `ok` and exit 0.

The module reads its settings from `config` (stdlib-only, and the single source
of the defaults and the record path) and `push_state`. Importing the package
also loads the upstream server through `__init__`; measured at about 50 ms, which
is well within the 5 s healthcheck timeout. It never touches git and doesn't
depend on `VAULT_PATH` resolving. An unparsable threshold falls back to the
default (off). Startup validation has already refused invalid values,
so that fallback only matters if someone changes the env on a running container.

Alternative: a shell script like the sidecar's. Rejected because the `mcp` image
already has Python, and parsing JSON in shell is fragile.

### 6. Off by default (`0`); operators opt in

`VAULT_GIT_PUSH_STALE_AFTER=0`. The `mcp` container's health decides whether it
serves traffic in some setups: Traefik's Docker provider stops routing to an
unhealthy container, and Swarm or autoheal restart it, which would loop because
a restart can't fix a credential. A default-on check would turn a backup outage
into an MCP outage for those users. The sidecar's sync check is on by default,
but the sidecar serves nothing, so that precedent doesn't carry over.

Operators who know nothing acts on `mcp` health turn it on. The README suggests
10800 (three hours): long enough to ride out network blips and short forge
incidents, given the 300 s push max-interval, and short enough that a revoked
credential surfaces the same day. The push heartbeat (`VAULT_GIT_HEARTBEAT_URL`)
remains the recommended way to detect an outage, since it's external and also
catches a dead container or host.

Validated in `validate_gitsync()` as a non-negative integer, the same way the
sweep interval is.

Alternative: on by default at three hours. Rejected for the routing and restart
reasons above. Detection by default still improves without it: #5 and #6 apply
to every deployment with no config.

## Risks / Trade-offs

- [The state file can't be written, for example a read-only `/tmp`] → the push
  check stays healthy through an outage. Mitigation: the write failure is logged
  at warning, the error-level push log still fires, and the image runs as a user
  with a writable `/tmp`.
- [The worker thread dies or hangs] → no new failures are recorded, so the push
  check stays healthy. The port check doesn't catch it either. This is a
  pre-existing gap, out of scope here.
- [A wall-clock jump makes the duration wrong] → bounded by the jump's size, and
  a container's clock is the host's. Accepted.
- [A transient blip lasts longer than the threshold] → reported as unhealthy.
  That is correct: nothing was backed up for that long. Operators can raise the
  threshold or set it to `0`.
- [Off by default means most deployments never enable it] → accepted. The
  README places it beside the push heartbeat as the second detection option,
  and the error-level push log fires for everyone.

## Migration Plan

No migration. Upgrading the image swaps the inline probe for the new script,
which behaves the same with the default `0`. To enable the push check, set
`VAULT_GIT_PUSH_STALE_AFTER` (10800 suggested). To roll back, redeploy the
previous image. The state file is in `/tmp` and nothing else reads it.
