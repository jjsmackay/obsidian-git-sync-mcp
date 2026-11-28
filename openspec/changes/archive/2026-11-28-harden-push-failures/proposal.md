# Proposal

## Why

A deployment's push credential was revoked and every push failed for about 15
days. The worker kept committing locally, the container stayed healthy, and the
only trace was `git-worker push failed (rc=128)` every few seconds. That line
can't tell an auth failure from a network error, and nothing outside the logs
changed. Once the credential was replaced and the container redeployed, 432
commits still sat unpushed, because the worker only pushes after making a new
commit. They went out when someone wrote a throwaway note to trigger one.

Each of these three gaps (issues #5, #6, #7) would have shortened the outage on
its own. Together they turn a silent two-week backup gap into an unhealthy
container within hours, with the cause in the log.

## What Changes

- **Push the backlog on startup (#5).** When a remote is configured, the worker
  treats the repository as possibly holding unpushed commits at startup and
  runs a push in its first quiet window, so commits left by an earlier failure
  go out without waiting for a new vault edit.
- **Say why a push failed (#6).** A failed push logs the last lines of git's
  error output with any credentials in URLs redacted. The first failure after a
  success logs at error level; identical repeats drop to debug, with a periodic
  reminder that the streak is ongoing; a changed error logs again; recovery logs
  once with the streak's length.
- **Fail the healthcheck when pushes keep failing (#7).** The worker records
  when the current run of failed pushes began, in a state file outside the
  vault. The `mcp` healthcheck keeps its port check and also fails once pushes
  have failed continuously for longer than `VAULT_GIT_PUSH_STALE_AFTER`
  seconds. The check is off by default (`0`): some setups stop routing to an
  unhealthy container or restart it, which would turn a backup outage into an
  MCP outage, so operators opt in where nothing acts on `mcp` health. The
  signal is push success, not commit activity, which carried on throughout the
  outage. Detection only: a restart would not fix a bad credential.

## Capabilities

### New Capabilities

_None._

### Modified Capabilities

- `git-worker`: startup backlog push; push failures logged with git's redacted
  diagnostic and rate-limited as a streak; the worker records how long pushes
  have been failing, in a form another process can read.
- `container-deployment`: the `mcp` healthcheck can also report sustained push
  failure, governed by a new, validated `VAULT_GIT_PUSH_STALE_AFTER` (off by
  default).

## Impact

- `src/obsidian_git_sync/worker.py`: startup backlog flag, push-failure
  logging, push-state recording.
- `src/obsidian_git_sync/config.py`: `VAULT_GIT_PUSH_STALE_AFTER`, validated
  fail-closed with the other `VAULT_GIT_*` values.
- New healthcheck entry point in the package (`pyproject.toml` script), used by
  the `mcp` image's `HEALTHCHECK` in place of the inline port probe.
- `Dockerfile`, `.env.example`, `README.md`, `docker-compose.yml` comment.
- Tests in `tests/` against a temporary repo and bare remote, including a
  remote that rejects pushes.
- A healthy deployment changes in two visible ways: one extra fetch and push
  shortly after each start (a no-op when nothing is pending, which also fires
  the heartbeat if one is configured), and a small state file under `/tmp`.
