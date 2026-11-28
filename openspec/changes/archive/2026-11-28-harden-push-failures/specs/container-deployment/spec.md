# Spec Delta

## ADDED Requirements

### Requirement: Healthcheck reports sustained push failure

The `mcp` service `HEALTHCHECK` SHALL fail when pushes have failed continuously
for longer than `VAULT_GIT_PUSH_STALE_AFTER` seconds, judged from the worker's
push-failure record, in addition to failing when the MCP port is not accepting
connections. `0` SHALL disable the push check, and SHALL be the default, so an
upgrade does not change the health of an existing deployment. The healthcheck
SHALL pass the push check when git
sync is disabled, when no remote is configured, or when no push-failure record
exists. When it fails, its output SHALL state how long pushes have been failing
and the threshold. The check SHALL use only what is already in the image.

`VAULT_GIT_PUSH_STALE_AFTER` SHALL be validated with the other `VAULT_GIT_*`
values at startup: a value that is not a non-negative integer SHALL refuse to
start the server.

#### Scenario: Healthy while pushes succeed

- **WHEN** the server is listening and the last push succeeded
- **THEN** the healthcheck succeeds

#### Scenario: Healthy during a short outage

- **WHEN** the server is listening and pushes have been failing for less than
  the threshold
- **THEN** the healthcheck succeeds

#### Scenario: Unhealthy after a sustained outage

- **WHEN** the server is listening and pushes have been failing for longer than
  the threshold
- **THEN** the healthcheck fails, and its output states the failure duration
  and the threshold

#### Scenario: Port check still applies

- **WHEN** nothing is listening on the MCP port
- **THEN** the healthcheck fails regardless of push state

#### Scenario: Push check off by default

- **WHEN** `VAULT_GIT_PUSH_STALE_AFTER` is unset or `0` and pushes have been
  failing for any length of time
- **THEN** the healthcheck succeeds while the port is listening

#### Scenario: Invalid threshold refuses to start

- **WHEN** git sync is enabled and `VAULT_GIT_PUSH_STALE_AFTER` is not a
  non-negative integer
- **THEN** startup validation fails, naming `VAULT_GIT_PUSH_STALE_AFTER`
