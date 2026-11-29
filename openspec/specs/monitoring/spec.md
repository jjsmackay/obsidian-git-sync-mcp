# monitoring Specification

## Purpose
TBD - created by archiving change monitoring. Update Purpose after archive.

## Requirements

### Requirement: Push heartbeat on successful sync

When a heartbeat URL is configured, the worker SHALL send a single GET to it at
the end of a push cycle that leaves nothing owed to the remote, either because
a push has just succeeded or because there was nothing to push. It SHALL NOT
send one while commits remain unpushed, while the worker is degraded (see the
`git-worker` capability), from the shutdown flush, or when no remote is
configured (commit-only mode). When no heartbeat URL is configured, no heartbeat
SHALL ever be sent.

A beat asserts three things together: the worker is running, its last cycle
that attempted git work completed without a git failure, and the remote is up
to date. Silence means one of: the worker is dead, it cannot stage or commit,
or it has commits it cannot push.

The degraded term is required. A worker whose staging fails owes the remote
nothing, exactly like an idle one, so without it the beat would continue
through a total outage.

The worker SHALL decide eligibility from the state it already keeps for pushes
and cycle health, and SHALL NOT keep a second record of push failure for the
heartbeat.

#### Scenario: Successful push fires the heartbeat

- **WHEN** a push completes successfully and a heartbeat URL is configured
- **THEN** a single GET is sent to that URL

#### Scenario: An idle worker with nothing to push still beats

- **WHEN** a push cycle runs, a heartbeat URL and a remote are configured, the
  worker is not degraded, and there is nothing unpushed
- **THEN** a heartbeat is sent, because the remote is up to date

#### Scenario: A degraded worker does not beat

- **WHEN** the worker is degraded, for example because staging is failing, so
  nothing reaches the index and nothing is owed to the remote
- **THEN** no heartbeat is sent, and none is sent until a cycle completes
  without a git failure

#### Scenario: Failed push does not fire the heartbeat

- **WHEN** a push fails, times out or raises
- **THEN** no heartbeat is sent

#### Scenario: Unpushed commits keep suppressing the heartbeat

- **WHEN** a cycle leaves commits unpushed
- **THEN** no heartbeat is sent on that cycle or any later cycle until a push
  succeeds

#### Scenario: No beat after a restart until a push has succeeded

- **WHEN** the worker has just started with a remote configured
- **THEN** no heartbeat is sent before its first push attempt has succeeded,
  so a worker restarted while the remote is unreachable stays silent

#### Scenario: The shutdown flush does not beat

- **WHEN** the worker is stopped and makes its final push attempt
- **THEN** no heartbeat is sent, whether or not that push succeeds

#### Scenario: Commit-only mode never beats

- **WHEN** no remote is configured
- **THEN** no heartbeat is ever sent, whatever the heartbeat URL is set to

#### Scenario: Disabled by default

- **WHEN** no heartbeat URL is configured
- **THEN** no heartbeat is ever sent

### Requirement: Safe ping discipline

The heartbeat ping SHALL follow no redirects, read at most a small bounded
number of bytes of the response, use a short timeout, and never log the full URL
(only the host and the exception type), since the URL may be a capability URL
with a secret in its path. A ping failure SHALL be logged and swallowed and
SHALL NOT affect sync.

#### Scenario: A failing heartbeat never breaks sync

- **WHEN** the heartbeat endpoint is unreachable or errors
- **THEN** the failure is logged (host + error type only) and the worker
  continues normally

#### Scenario: Redirects are not followed

- **WHEN** the heartbeat URL responds with a redirect
- **THEN** the ping does not follow it

### Requirement: Heartbeat configuration is validated fail-closed

When `VAULT_GIT_HEARTBEAT_URL` is set, `validate_gitsync()` SHALL require it
to be an http(s) URL with a host, failing closed at startup otherwise. An empty
value disables the heartbeat and is always valid.
`VAULT_GIT_HEARTBEAT_INTERVAL` SHALL be required to parse as a positive integer
number of seconds, failing closed at startup otherwise, so a typo cannot
silently remove the cadence floor.

#### Scenario: Bad scheme refuses to start

- **WHEN** the extension is enabled and the heartbeat URL is not an http(s) URL
  with a host
- **THEN** `validate_gitsync()` raises and the server fails closed at startup

#### Scenario: Empty heartbeat URL is valid

- **WHEN** the heartbeat URL is empty
- **THEN** validation passes and no heartbeat is configured

#### Scenario: Non-positive or unparseable interval refuses to start

- **WHEN** the extension is enabled and the heartbeat interval is not a positive
  integer
- **THEN** `validate_gitsync()` raises and the server fails closed at startup

### Requirement: Heartbeat cadence has a configurable floor

The worker SHALL NOT send heartbeats more often than a configured minimum
interval, which SHALL default to 60 seconds and SHALL be overridable via
`VAULT_GIT_HEARTBEAT_INTERVAL`. An idle worker evaluates its push window every
debounce period, far more often than a monitor needs. The floor SHALL NOT delay
the first eligible beat, and SHALL NOT cause a beat to be sent for a cycle that
was not itself eligible. The floor is a minimum only: a healthy worker under
sustained writes MAY go without beating for as long as
`VAULT_GIT_PUSH_MAX_INTERVAL` plus the time a push takes.

#### Scenario: Rapid eligible cycles collapse to one beat

- **WHEN** several push cycles complete with nothing owed to the remote within
  one interval
- **THEN** exactly one heartbeat is sent for that interval

#### Scenario: The first eligible cycle beats immediately

- **WHEN** the worker's first eligible push cycle completes after startup
- **THEN** a heartbeat is sent without waiting out an interval

#### Scenario: Override is honoured

- **WHEN** the interval variable is set to a value other than the default
- **THEN** that value is used as the minimum spacing between heartbeats

#### Scenario: A suppressed cycle does not beat later by accident

- **WHEN** an interval elapses in which every push cycle left commits unpushed
- **THEN** no heartbeat is sent for that interval

#### Scenario: A failing monitor is not retried every cycle

- **WHEN** a heartbeat is attempted and the monitor does not answer
- **THEN** the next attempt waits out the interval like any other beat
