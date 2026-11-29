# Design

## Context

See proposal.md, Why. The relevant current state:

- The worker has a `degraded` flag (`surface-stage-failures`): set by a failed
  stage or commit, cleared only by a cycle whose git commands all succeed.
- The worker's `_unpushed` flag starts set whenever a remote is configured
  (`harden-push-failures`), so the first quiet window after startup always
  attempts a push. It is cleared only by a successful push. A push that fails,
  hangs or raises leaves it set and starts or extends a push-failure streak,
  which is written to a push-state file for the mcp healthcheck.
- `heartbeat.ping()` already implements the safe ping discipline (no redirects,
  bounded read, short timeout, host-only logging) and is fail-soft. The git-sync
  work is a change of trigger, not of transport.
- The push cycle is entered every time the event queue stays quiet for the
  debounce window (10s by default), or when a push is overdue under load. That
  is a far higher-frequency clock than a monitor wants.
- `obsidian-sync/healthcheck.sh` computes the freshness verdict and is the image
  `HEALTHCHECK` on a 30s interval. It is deliberately network-free.
- The same sidecar image runs as two Compose services: `obsidian-sync`, and the
  optional `obsidian-sync-nested` with its own config volume. Compose passes the
  main sidecar's settings through by name and maps `NESTED_SYNC_*` onto the same
  in-container names for the nested one.
- The sidecar image is `node:22-bookworm-slim`, which ships neither `curl` nor
  `wget`. `node`, `bash`, `stat` and coreutils `timeout` are present.

## Goals / Non-Goals

**Goals:**

- One beat per healthy interval from each service, consumable by a push-style
  monitor with a fixed expected interval.
- No new process, timer or package in either image.
- The sidecar's health verdict stays exactly as decided today; reporting cannot
  make a healthy sidecar look unhealthy.

**Non-Goals:**

- Recovery. No watchdog, no self-restart, no orchestrator integration.
- A pull-style health endpoint on the sidecar. Push covers container and host
  death with the same mechanism and needs no listener.
- Passing the sidecar's remaining settings (freshness window, poll interval)
  through Compose. Unrelated to this change.
- Validating `SYNC_HEARTBEAT_URL` at sidecar start. A typo in a monitor URL must
  not stop sync; a bad URL shows up as a failure line in the health output and
  as a monitor that never goes green.

## Decisions

### The git beat fires on cycle outcome, not on the push call

The beat moves from the `push.ok` branch to the end of the push cycle. A cycle
is eligible when a heartbeat URL and a remote are configured, the worker is not
degraded, and `_unpushed` is clear once the cycle finishes. That covers "a push
just succeeded" and "there was nothing to push".

The degraded term is required. "Nothing owed to the remote" is equally true of a
worker whose staging fails before anything reaches the index: nothing staged,
nothing committed, nothing unpushed. Without the term the beat would have
continued through the outage `surface-stage-failures` describes.

Alternatives considered:

- *Keep push-only and widen the monitor's interval to hours.* No code, but the
  monitor then tolerates hours of a wedged worker and the interval is a guess
  about editing habits.
- *Beat every cycle regardless of outcome.* Fixed cadence, but a push that fails
  forever keeps the monitor green.

### No new failure state: the beat reads what the worker already tracks

`harden-push-failures` added a push-failure streak and a push-state file. The
beat needs neither. Every way a push cycle can fail (push rejected, git timed
out, an unexpected exception, no branch to push) leaves `_unpushed` set, and a
streak only ever exists while `_unpushed` is set. So `_unpushed` plus `degraded`
is the whole eligibility test, and the only state this change adds is a
monotonic timestamp of the last beat.

The startup push makes the first beat stronger than the original design
assumed. Because `_unpushed` starts set, the worker cannot beat after a restart
until one push has actually succeeded, so the first beat always follows a real
round trip to the remote. A worker restarted during a remote outage stays
silent.

The beat and the push-staleness healthcheck report the same failure by different
routes. The healthcheck turns a long push outage into container health, for
setups that read health. The beat goes silent from the first failed cycle and
reaches a monitor outside the host. Neither depends on the other.

### The shutdown flush does not beat

`stop()` makes one last push attempt from the caller's thread. That attempt
does not beat. A beat there would tell the monitor the worker is healthy at the
moment it stops, and a hanging monitor would add up to the ping timeout to a
shutdown that is otherwise instant when nothing is pending.

### The cadence floor lives in the worker, not in a timer

A monotonic timestamp of the last beat, compared against the interval at the
eligibility check. No thread, no scheduler: if the loop stops turning, beats
stop, which is the signal wanted. A separate timer thread would keep beating
after the worker died.

The floor does not delay the first eligible beat. The timestamp is taken before
the ping is sent, so a failing monitor is tried once per interval, not once per
debounce window.

`VAULT_GIT_HEARTBEAT_INTERVAL`, default 60s, mirrors the upstream server's
`VAULT_MCP_HEARTBEAT_INTERVAL` in name and default.

### The floor is a minimum; the monitor interval follows the push interval

The floor bounds how often the worker beats. It does not bound how long a
healthy worker can stay quiet. Under sustained writes the queue never goes
quiet, commits accumulate, and the worker legitimately owes the remote until
the overdue push fires, up to `VAULT_GIT_PUSH_MAX_INTERVAL` (300s by default)
later. An idle worker beats about once per floor.

So the monitor's expected interval must exceed the larger of the two, plus the
time a push takes. The documentation recommends twice
`VAULT_GIT_PUSH_MAX_INTERVAL` (600s with defaults). The original version of
this design compared the monitor interval with the floor alone, which would
flap under load.

### The sidecar beat wraps the healthcheck

A new `report` script becomes the image's `HEALTHCHECK` command. It runs
`healthcheck`, prints its output, sends the beat only on success, and exits
with the captured code.

Alternatives considered:

- *Ping from inside `healthcheck.sh`.* Fewer files, but then `docker exec
  <container> healthcheck`, the documented manual diagnostic, would emit a beat.
- *A background beat loop in the entry point.* Its own clock, but it adds a
  process to reason about against the entry point's `exec` model.

Docker's `--interval=30s` is the only recurring clock the image has without
adding a process.

### The ping is a small node script with a hard deadline

`node` is the only HTTP client in the image. The ping is its own script,
`heartbeat-ping`, installed beside the other commands. The first version of
this design called for a `node -e` one-liner inside the wrapper; a separate
file reads better, needs no shell quoting, and gives the operator a way to test
the wiring by hand (`docker exec <container> heartbeat-ping`).

- The URL is read from the environment, never from the command line, so it does
  not appear in the process list.
- Node's `http.get` does not follow redirects; any status outside 2xx is
  reported as a failure by status code.
- The body is discarded after at most 1024 bytes.
- One 5s deadline covers DNS, connect and response. The wrapper also runs the
  script under `timeout 8`, in case node itself stalls.
- Failures print the host and the error code or HTTP status only.
- The script exits non-zero on failure so a hand-run test is scriptable; the
  wrapper ignores that exit code.

The image's `HEALTHCHECK --timeout` rises from 5s to 15s. The ping must finish
before Docker's timeout, or a hanging monitor would get the check killed and
recorded as a failure. The freshness check is a `stat`, so the longer timeout
costs nothing.

### Each sidecar gets its own URL, and the nested one never inherits

The main sidecar takes `SYNC_HEARTBEAT_URL` passed through by name: unset in
`.env`, it is absent from the container. The nested sidecar takes
`SYNC_HEARTBEAT_URL=${NESTED_SYNC_HEARTBEAT_URL-}`: unset, it reaches the
container empty, and empty disables the beat. Compose cannot leave a mapped
variable unset, which is why empty and unset mean the same thing here, unlike
`SYNC_CONFIGS`, where empty is a setting.

Passing the nested sidecar the main URL would have both clients beating one
monitor, and either one alone would keep it green.

## Risks / Trade-offs

- **A stuck rebase, a failing stage or a rejected push suppresses the git beat,
  and the monitor cannot tell these from a dead worker.** Intended: all need a
  human, and the worker's logs say which. The upstream liveness heartbeat keeps
  beating if the process is alive, which is why the docs describe every beat.
- **A short network blip silences the git beat until the next push succeeds.**
  The recommended monitor interval absorbs blips shorter than itself.
- **The ping runs on the worker thread.** A hanging monitor costs the worker up
  to the 10s ping timeout once per floor interval. Same exposure as today's
  post-push ping, now at a bounded rate.
- **An un-bootstrapped sidecar never beats**, so its monitor is down until
  someone bootstraps. Correct, and called out in the sidecar README.
- **A one-off container sharing a running sidecar's config volume** (for example
  `compose run --rm obsidian-sync sh`) sees the same fresh log and beats too.
  The beats are true, and stop with the real sidecar.
- **Shell and Node in the sidecar are not covered by pytest.** The repo has no
  shell test harness and this change does not add one. Verification of the
  sidecar half is a manual procedure against a local listener.
- **A failing ping is visible only in the health log** (`docker inspect`), not
  in `docker logs`. Kept short and host-only.
- **`.env` reaches the mcp service whole** (`env_file`), so the sidecar URLs are
  present in the mcp container's environment too. Nothing there reads them.

## Migration Plan

Every beat is disabled when its variable is unset, and the git-sync trigger
change is only observable with a heartbeat URL configured.

1. Ship the code; behaviour is unchanged until a URL is set.
2. Create the monitors, then set the variables in the deployment's environment
   file and restart. Each monitor goes green on its first healthy beat.
3. Rollback is unsetting the variables. Reverting the image restores push-only
   git beats.

A deployment that already sets `VAULT_GIT_HEARTBEAT_URL` should review its
monitor's interval: beats become regular, where before they followed edits.
