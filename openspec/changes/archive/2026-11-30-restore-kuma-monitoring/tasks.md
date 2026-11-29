# Tasks

## 1. Git-sync heartbeat config

- [x] 1.1 Add `VAULT_GIT_HEARTBEAT_INTERVAL` (default `60`) to `config.py` as a
  raw env string in the file's existing style, plus a `heartbeat_interval()`
  accessor; test that the accessor returns 60 by default
- [x] 1.2 Extend `validate_gitsync()` to check the interval is a positive
  integer, failing closed; test a non-integer value, zero, a negative value and
  the default

## 2. Git-sync heartbeat trigger

- [x] 2.1 Move the beat out of the `push.ok` branch and into the end of the
  push cycle, gated on a URL and a remote being configured, the worker not
  being degraded, and nothing being left unpushed; test a beat after a
  successful push and none after a failed one
- [x] 2.2 Make an idle cycle eligible; test that a clean idle worker pings, and
  that a degraded one does not despite owing nothing to the remote
- [x] 2.3 Test that the beat resumes after a degraded worker completes a clean
  cycle
- [x] 2.4 Test the startup case: no beat until the first push after startup
  has succeeded, and none while a push-failure streak continues
- [x] 2.5 Add the monotonic cadence floor from `heartbeat_interval()`; test
  that several eligible cycles inside one interval produce one ping, that the
  first eligible cycle pings at once, and that ineligible cycles produce none
  however much time passes
- [x] 2.6 Keep the shutdown flush from beating; test that `stop()` on an idle
  worker sends no ping
- [x] 2.7 Test that commit-only mode never beats, and that `from_config` passes
  the interval through
- [x] 2.8 Run the full suite with `uv run --extra dev python -m pytest`

## 3. Sidecar heartbeat

- [x] 3.1 Add `obsidian-sync/heartbeat-ping.js`: one GET to
  `SYNC_HEARTBEAT_URL`, no redirects followed, at most 1024 bytes read, a 5s
  overall deadline, host and error type only on failure
- [x] 3.2 Add `obsidian-sync/report.sh`: runs `healthcheck`, prints its output,
  pings only on success and only when the URL is non-empty, exits with the
  captured code
- [x] 3.3 Install both in the sidecar `Dockerfile` (mode 0755, beside the
  existing scripts), point `HEALTHCHECK` at `report` and raise `--timeout` to
  15s; verify `docker build` and `docker inspect`
- [x] 3.4 Confirm `healthcheck.sh` is unchanged (`git diff` touches no line)
- [x] 3.5 Pass `SYNC_HEARTBEAT_URL` to `obsidian-sync` by name, and map
  `NESTED_SYNC_HEARTBEAT_URL` onto it for `obsidian-sync-nested`; verify with
  `docker compose config` for no profile, `obsidian` and `nested`, with the
  variables unset and set

## 4. Verification against a local listener

- [x] 4.1 `report` with no URL set: output and exit code match `healthcheck`
- [x] 4.2 A passing check with a URL set sends exactly one request; a failing
  check sends none and still prints the age and threshold
- [x] 4.3 A 302 is not followed; an unreachable endpoint and a hanging listener
  leave the exit code at 0, print no URL, and finish inside the healthcheck
  timeout

## 5. Documentation

- [x] 5.1 Add `VAULT_GIT_HEARTBEAT_INTERVAL` to `.env.example` and the README
  table, and rewrite the `VAULT_GIT_HEARTBEAT_URL` text for the new meaning
- [x] 5.2 Add `VAULT_MCP_HEARTBEAT_URL` and `VAULT_MCP_HEARTBEAT_INTERVAL` to
  `.env.example` in the upstream section, attributed to the upstream server
- [x] 5.3 Add `SYNC_HEARTBEAT_URL` and `NESTED_SYNC_HEARTBEAT_URL` to the
  sidecar block of `.env.example`, commented out like its neighbours
- [x] 5.4 Update the README monitoring section to five layers, with a table
  giving, for each beat, its variable, what a beat asserts, what silence means
  and the monitor interval to configure; include the reachability caveat and
  the capability-URL warning
- [x] 5.5 Document the sidecar beat in `obsidian-sync/README.md` beside the
  health section and in its settings tables, including that an un-bootstrapped
  sidecar never beats
- [x] 5.6 Keep the "detection is not recovery" wording accurate next to the new
  heartbeat

## 6. Deployment (operator step, outside the repo)

- [ ] 6.1 Create the monitors, set the heartbeat URLs in the deployment's
  environment file, restart, and confirm each monitor goes green
- [ ] 6.2 Confirm each monitor alerts on silence: stop the sidecar and check
  its monitor goes down within its interval and retries
