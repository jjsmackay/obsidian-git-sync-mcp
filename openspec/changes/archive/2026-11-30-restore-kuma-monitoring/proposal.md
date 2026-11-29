# Proposal

## Why

The stack computes correct health verdicts and tells nobody outside the Docker
daemon. The sidecar's sync-freshness verdict exists only as container health,
which nothing external reads. The git-sync push heartbeat fires only after a
push, so its cadence follows editing habits and no fixed-interval push monitor
(Uptime Kuma, Healthchecks.io and the like) can be configured against it. And
neither the README nor `.env.example` tells an operator how to wire a monitor.
That is how a three-day wedged-sync outage went unnoticed.

This closes the gap without adding recovery. Automatic restart-on-stall stays
out of scope: detection that reaches a human comes first.

Both changes this one builds on have landed. `surface-stage-failures` gave the
worker its degraded flag. `harden-push-failures` made the worker push its
backlog on startup and record push-failure streaks, and added an optional
push-staleness check to the mcp healthcheck. This proposal was first written
before the second of those, and before the nested sidecar and the sidecar
settings passthrough existed; it has been revised against all three.

## What Changes

- **BREAKING** (behavioural, opt-in only): the git-sync heartbeat changes
  meaning from "a push just succeeded" to "the worker finished a push cycle
  clean and owes the remote nothing". It now also fires when there was nothing
  to push, is suppressed while the worker is degraded, and is rate-limited.
  Silence means the worker is dead, cannot stage or commit, or has commits it
  cannot push. Deployments with no heartbeat URL are unaffected.
- New `VAULT_GIT_HEARTBEAT_INTERVAL` (default 60s): the minimum spacing between
  git-sync beats, named after the upstream server's own heartbeat interval.
  Validated fail-closed.
- The beat reuses the state the worker already keeps (its unpushed flag and its
  degraded flag). It adds no failure tracking of its own: the only new state is
  the time of the last beat.
- The shutdown flush does not beat, so a hanging monitor cannot delay shutdown.
- New `SYNC_HEARTBEAT_URL` for the `obsidian-sync` sidecar: an outbound beat
  sent only when the existing sync-freshness check passes, so a wedged `ob`
  goes silent. Disabled when unset or empty.
- New `NESTED_SYNC_HEARTBEAT_URL` in Compose, mapped onto `SYNC_HEARTBEAT_URL`
  in the `obsidian-sync-nested` service. The nested sidecar is a separate Sync
  client with its own state, so it is a separate monitor with its own URL, and
  never inherits the main sidecar's.
- The sidecar image's `HEALTHCHECK` runs a thin `report` wrapper, so the beat
  rides Docker's existing 30s clock. `healthcheck` itself stays a pure,
  network-free diagnostic an operator can run by hand.
- Documentation of every beat, including the upstream server's
  `VAULT_MCP_HEARTBEAT_URL` (which already works and only lacked an entry in
  `.env.example`) and the interval a monitor should be configured for against
  each.

Not in scope: restarting a stalled sidecar. That is a separate change, deferred
until these beats have run long enough to show the freshness window does not
flap.

## Capabilities

### New Capabilities

_None._

### Modified Capabilities

- `monitoring`: the heartbeat trigger changes from "after a successful push" to
  "after a push cycle that leaves nothing owed to the remote", gains a
  minimum-interval floor, and the interval joins the fail-closed validation.
- `obsidian-sync-sidecar`: a new optional outbound heartbeat gated on the
  sync-freshness verdict, carried by a reporting wrapper around the existing
  healthcheck, passed by Compose to the main and the nested sidecar separately.
- `docs`: the monitoring layers become five, and the documented configuration
  grows by the new variables and by monitor-interval guidance.

## Impact

- `src/obsidian_git_sync/worker.py`: beat moves from the push-success branch to
  the end of the push cycle, with a rate-limit gate.
- `src/obsidian_git_sync/config.py`: new interval variable, accessor and
  validation.
- `obsidian-sync/`: new `report.sh` and `heartbeat-ping.js`, `HEALTHCHECK`
  command and timeout change, README. `healthcheck.sh` is unchanged.
- `docker-compose.yml`: heartbeat variable passed to both sidecar services.
- `.env.example`, `README.md`: new variables, the fifth monitoring layer and
  monitor-interval guidance.
- `tests/`: worker beat-trigger cases and interval validation.
- No new runtime dependency: the sidecar image has neither `curl` nor `wget`,
  so its ping uses the `node` binary the image already ships.
- All heartbeats stay disabled by default and fail soft.
