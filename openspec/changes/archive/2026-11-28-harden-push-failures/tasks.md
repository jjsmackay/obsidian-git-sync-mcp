# Tasks

## 1. Startup backlog push (#5)

- [x] 1.1 Initialise `_unpushed` to `bool(remote)` in `GitWorker.__init__`; verify with a `tests/test_git_worker.py` test that commits made directly in a tmp repo before the worker starts reach the bare remote after one debounce window with no event enqueued
- [x] 1.2 Verify the edge cases with tests: a worker started with nothing pending pushes without error and leaves the bare remote unchanged; a worker with no remote runs no push at startup

## 2. Push-failure diagnostic and streak logging (#6)

- [x] 2.1 Add a pure `_push_diagnostic(stderr)` helper (last 5 non-empty lines joined with ` | `, URL userinfo redacted to `scheme://***@`, then capped at 500 chars); verify with unit tests covering redaction of `https://user:token@host/...`, a token-only `https://token@host`, the line tail, and that truncation never exposes a redacted secret
- [x] 2.2 Replace the bare `push failed (rc=…)` warning with streak tracking: ERROR on the first failure, DEBUG on identical repeats, WARNING on a changed diagnostic, and a WARNING reminder with duration and attempt count at most once per `_PUSH_REMINDER_INTERVAL` (3600 s); verify with `caplog` tests using an injectable clock: three identical failures give one entry above DEBUG, a changed diagnostic gives a WARNING, and crossing the reminder interval gives one reminder
- [x] 2.3 Log recovery once at INFO with streak duration and attempt count on the first successful push after failures; verify with a test that fails twice, then succeeds, and asserts exactly one INFO recovery line
- [x] 2.4 Verify end to end against a bare remote that rejects pushes (e.g. a `pre-receive` hook printing a message and exiting 1): the ERROR entry carries the hook's message and the exit code

## 3. Push-state record (#7, worker side)

- [x] 3.1 Add a `push_state_path` constructor argument (production default `/tmp/obsidian-git-sync/push-state.json`, wired in `from_config`), with an atomic write (temp file plus `os.replace`) of `failing_since`, `attempts` and `last_error` on every failed push, and a delete on a successful push; verify with tests that the file appears with a wall-clock `failing_since` on first failure, keeps it across further failures, and is removed on success
- [x] 3.2 Leave an existing record alone at startup when a remote is configured, and delete it at startup in commit-only mode; verify with two tests seeding a record before construction
- [x] 3.3 Make write and delete errors fail-soft (log at WARNING, worker keeps running); verify with a test pointing the path at an unwritable location and asserting the push loop continues
- [x] 3.4 Verify commits and sweeps never touch the record: with a streak recorded, process an `MCP_WRITE` and a `SYNC_SWEEP` and assert `failing_since` is unchanged
- [x] 3.5 Count any other exception out of the push cycle as a failed push (code `exception`, traceback on entries above debug only); verify with a test that makes `git.push` raise `OSError` three times and asserts one ERROR entry carrying a traceback, quieter repeats, and a written record

## 4. Healthcheck and configuration (#7, container side)

- [x] 4.1 Add `VAULT_GIT_PUSH_STALE_AFTER` (default `0`, off) to `config.py` with an accessor, validated in `validate_gitsync()` as a non-negative integer; verify with tests that `abc` and `-1` fail naming the variable, and unset, `0` and `10800` pass
- [x] 4.2 Add the stdlib-only `obsidian_git_sync/healthcheck.py` with `main()` (port probe, then push check per design decision 5) and register `obsidian-git-sync-healthcheck` in `pyproject.toml`; verify with unit tests for each branch: port closed, disabled, no remote, threshold `0`, missing file, unparsable file, streak under threshold, streak over threshold (exit 1, output names duration and threshold)
- [x] 4.3 Switch the `Dockerfile` `HEALTHCHECK` to `CMD ["obsidian-git-sync-healthcheck"]`; verify by building the image and running `docker run --rm --entrypoint obsidian-git-sync-healthcheck <image>` (exits 1 with nothing listening) and checking `docker inspect` shows the new command
- [x] 4.4 Document `VAULT_GIT_PUSH_STALE_AFTER` in `.env.example` and the README config table, describe the push check where the README covers health and monitoring (off by default and why, 10800 suggested, the push heartbeat as the recommended external alternative), and update the `docker-compose.yml` healthcheck comment; verify by reading the rendered README section and grepping all three files for the variable

## 5. Integration

- [x] 5.1 Run `uv run --extra dev python -m pytest` and `openspec validate --all`; both pass
- [x] 5.2 Reproduce the outage shape locally: run the built image against a bare remote that rejects pushes with `VAULT_GIT_PUSH_STALE_AFTER=60`, confirm the log shows one ERROR with the rejection text, the container turns unhealthy after about a minute, then make the remote accept pushes, restart, and confirm the backlog pushes with no new edit and the container returns to healthy
