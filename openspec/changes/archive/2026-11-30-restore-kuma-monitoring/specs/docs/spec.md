# Spec Delta

## MODIFIED Requirements

### Requirement: Exposure and monitoring are documented

The README SHALL state that only the MCP port is published and document safe
remote exposure (reverse proxy / Cloudflare Tunnel / Tailscale) including
`VAULT_MCP_ALLOWED_HOSTS` / `VAULT_MCP_PUBLIC_URL`, and SHALL describe the five
monitoring layers (the mcp container healthcheck, the sidecar sync-freshness
healthcheck, the upstream liveness heartbeat, the git-sync heartbeat, and the
sidecar sync heartbeat), distinguishing what each one can and cannot detect.

#### Scenario: Exposure guidance is present

- **WHEN** a reader looks for how to reach the server remotely
- **THEN** the README documents putting it behind a proxy/tunnel and setting the
  allowed-hosts / public-URL variables, with no tunnel baked into the project

#### Scenario: Monitoring layers are distinguished

- **WHEN** a reader looks for monitoring
- **THEN** the README distinguishes the mcp container healthcheck, the sidecar
  sync-freshness healthcheck, the upstream server-liveness heartbeat, the
  git-sync heartbeat, and the sidecar sync heartbeat

#### Scenario: Healthcheck and heartbeat are distinguished for the sidecar

- **WHEN** a reader compares the sidecar's two monitoring layers
- **THEN** the README states that they share one signal and one cadence, and
  that the healthcheck reports into Docker while the heartbeat is what reaches
  anything outside the host

#### Scenario: Detection is not presented as recovery

- **WHEN** a reader looks for what happens when a healthcheck fails
- **THEN** the README states that an unhealthy container is not restarted by
  Docker or Compose on its own, and names what an operator must add for
  automatic recovery

## ADDED Requirements

### Requirement: Push-monitor wiring is documented

The documentation SHALL give an operator everything needed to point a push-style
monitor at the deployment without reading the code: for each heartbeat, the
variable that carries it, what a beat asserts, what silence means, and the
interval the monitor should expect. It SHALL state that the git-sync monitor's
interval follows `VAULT_GIT_PUSH_MAX_INTERVAL`, not the heartbeat floor. It
SHALL note that the endpoint must be reachable from inside the container, so a
monitor behind an authenticating proxy must be addressed by an address that
skips the proxy, and that heartbeat URLs commonly carry a secret in the path
and so belong in the deployment's environment file, not in committed
configuration. `.env.example` SHALL carry an entry for every heartbeat variable
an operator sets, including the upstream server's own, which this package does
not read, and the nested sidecar's.

#### Scenario: Each heartbeat's meaning is documented

- **WHEN** a reader looks up any heartbeat
- **THEN** the docs name its variable, state what a beat asserts and what
  silence indicates, and give a monitor interval

#### Scenario: Reachability caveat is present

- **WHEN** a reader configures a heartbeat URL
- **THEN** the docs state that the container must be able to reach the endpoint,
  and warn that a public hostname behind an authenticating proxy will reject
  the beats

#### Scenario: Secret handling is stated

- **WHEN** a reader looks for where to put a heartbeat URL
- **THEN** the docs state that it may carry a secret in its path and belongs in
  the environment file, not in committed configuration

#### Scenario: Env-example covers every heartbeat variable

- **WHEN** `.env.example` is compared with the heartbeat variables an operator
  can set
- **THEN** each one appears there, with the upstream server's attributed to the
  upstream server and the nested sidecar's listed apart from the main one's
