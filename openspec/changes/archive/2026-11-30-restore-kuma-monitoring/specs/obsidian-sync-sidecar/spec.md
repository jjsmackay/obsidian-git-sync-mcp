# Spec Delta

## ADDED Requirements

### Requirement: Sidecar beats to a push monitor while sync is fresh

When `SYNC_HEARTBEAT_URL` is set to a non-empty value, the sidecar SHALL send a
single GET to it each time the image's health check runs and the sync-freshness
check passes, and SHALL NOT send one when that check fails. When the variable
is unset or empty, no heartbeat SHALL ever be sent. The beat SHALL ride the
health check's existing interval, adding no process or timer to the image.

Silence means the sidecar is wedged, stopped, not bootstrapped, or its host is
gone. A push-style monitor treats all of those as down, which is correct in
every case.

#### Scenario: Fresh sync beats

- **WHEN** the freshness check passes and a heartbeat URL is configured
- **THEN** a single GET is sent to that URL

#### Scenario: Wedged sync goes silent

- **WHEN** the freshness check fails because the sync log has gone stale
- **THEN** no heartbeat is sent

#### Scenario: Un-bootstrapped sidecar goes silent

- **WHEN** the sidecar has no configuration and therefore no sync log
- **THEN** no heartbeat is sent

#### Scenario: Disabled by default

- **WHEN** `SYNC_HEARTBEAT_URL` is unset or empty
- **THEN** no heartbeat is sent and the health check's output and exit status
  are those of the freshness check alone

### Requirement: Health reporting never changes the health verdict

The image `HEALTHCHECK` SHALL run a reporting command that exits with exactly
the status the sync-freshness check produced and preserves that check's output,
so the container's health state is decided by sync liveness alone. A heartbeat
that fails (unreachable monitor, DNS failure, timeout, error response) SHALL be
swallowed and SHALL NOT make a healthy sidecar report unhealthy. The freshness
check itself SHALL stay free of outbound network calls, so an operator can run
it by hand as a diagnostic without sending a beat.

#### Scenario: An unreachable monitor does not fail the container

- **WHEN** the freshness check passes but the heartbeat endpoint cannot be
  reached
- **THEN** the reporting command still exits 0

#### Scenario: Running the check by hand sends no beat

- **WHEN** an operator runs the freshness check directly
- **THEN** it reports the age and threshold as before and no heartbeat is sent

#### Scenario: A failing check still reports its reason

- **WHEN** the freshness check fails
- **THEN** the reporting command exits non-zero and its output still names the
  observed age and the threshold

### Requirement: Sidecar heartbeat follows the safe ping discipline

The sidecar ping SHALL follow no redirects, read at most a small bounded number
of bytes of the response, and give up soon enough to finish within the health
check's own timeout, so a hanging monitor cannot get the check killed. It SHALL
never print the full URL, only the host and the error type or HTTP status,
because the URL may carry a secret in its path, and SHALL NOT take the URL on
its command line. It SHALL require no package beyond what the sidecar image
already installs.

#### Scenario: Redirects are not followed

- **WHEN** the heartbeat URL responds with a redirect
- **THEN** no request is made to the redirect target

#### Scenario: A failure is reported without the URL

- **WHEN** the heartbeat endpoint is unreachable or errors
- **THEN** the output names the host and the error type only, and neither the
  URL's path nor its query appears

#### Scenario: A hanging monitor cannot stall the health verdict

- **WHEN** the heartbeat endpoint accepts the connection but never responds
- **THEN** the ping gives up and the reporting command exits with the freshness
  verdict inside the health check timeout

#### Scenario: No new package is installed

- **WHEN** the sidecar image is built
- **THEN** the heartbeat adds no package to the image

### Requirement: Compose gives each sidecar its own heartbeat URL

The Compose file SHALL pass `SYNC_HEARTBEAT_URL` to the main sidecar only when
it is set in the environment, leaving it unset in the container otherwise. It
SHALL set the nested sidecar's `SYNC_HEARTBEAT_URL` from
`NESTED_SYNC_HEARTBEAT_URL`, empty when that is unset. The nested sidecar SHALL
NOT receive the main sidecar's URL: each is a separate Sync client and a
separate monitor.

#### Scenario: No heartbeat when nothing is set

- **WHEN** neither `SYNC_HEARTBEAT_URL` nor `NESTED_SYNC_HEARTBEAT_URL` is set
- **THEN** the main sidecar's container has no `SYNC_HEARTBEAT_URL`, the nested
  sidecar's is empty, and neither sends a heartbeat

#### Scenario: Main URL does not reach the nested sidecar

- **WHEN** only `SYNC_HEARTBEAT_URL` is set
- **THEN** the main sidecar has that URL and the nested sidecar's
  `SYNC_HEARTBEAT_URL` is empty

#### Scenario: Each sidecar gets its own URL

- **WHEN** `SYNC_HEARTBEAT_URL` and `NESTED_SYNC_HEARTBEAT_URL` are set to
  different URLs
- **THEN** each sidecar's container has its own, and neither has the other's
