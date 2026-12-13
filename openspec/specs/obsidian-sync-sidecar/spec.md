# obsidian-sync-sidecar Specification

## Purpose
TBD - created by archiving change obsidian-sync-sidecar. Update Purpose after archive.

## Requirements

### Requirement: ob runs headless in the sidecar image

The sidecar image SHALL install `obsidian-headless` and provide a working `ob`
command that runs in the slim container without a display. The image build SHALL
satisfy `better-sqlite3`'s native requirements.

#### Scenario: Sidecar image builds

- **WHEN** the sidecar image is built
- **THEN** the build completes with `obsidian-headless` installed

#### Scenario: ob is invocable headless

- **WHEN** `ob --help` (or the CLI's version/help command) is run inside the built
  image
- **THEN** it runs successfully and prints its usage, with no display required

### Requirement: Sidecar is opt-in via a Compose profile

The `obsidian-sync` service SHALL be gated behind the Compose profiles `obsidian`
and `nested`. A plain `docker compose up` SHALL start only the `mcp` service; the
sidecar SHALL start only when one of those profiles is selected.

#### Scenario: Default up excludes the sidecar

- **WHEN** `docker compose config` is run with no profile
- **THEN** the resolved services do not include `obsidian-sync`

#### Scenario: Profile selects the sidecar

- **WHEN** `docker compose --profile obsidian config` is run
- **THEN** the resolved services include both `mcp` and `obsidian-sync`

#### Scenario: Nested profile brings the main sidecar

- **WHEN** `docker compose --profile nested config` is run without the `obsidian`
  profile
- **THEN** the resolved services include `obsidian-sync` as well as
  `obsidian-sync-nested`

### Requirement: Persisted state and shared vault

The `obsidian-sync` service SHALL persist `ob`'s configuration and sync state
(under `~/.config/obsidian-headless/`) on a named volume so credentials and
`state.db` survive restarts, and SHALL mount the same vault working tree the
`mcp` service uses so device edits and git sync operate on one tree.

#### Scenario: Config persists across restarts

- **WHEN** the sidecar's `ob` config directory is inspected
- **THEN** it is backed by a named volume (not the container's ephemeral layer)

#### Scenario: Vault is shared with mcp

- **WHEN** the `obsidian-sync` and `mcp` service volume mounts are compared
- **THEN** both mount the same vault working tree

### Requirement: Documented bootstrap

The change SHALL document the one-time interactive bootstrap (account login and
sync setup) using the CLI's actual subcommands, run via `docker compose run`
against the persisted volume, and the long-running command the service uses.

#### Scenario: Bootstrap steps are documented and match the CLI

- **WHEN** an operator follows the documented bootstrap
- **THEN** the commands shown are the ones `ob` actually provides (login + sync
  setup) and write into the persisted config volume

### Requirement: Idle sidecar auto-starts sync once bootstrapped

When the sidecar starts un-bootstrapped (no vault configured by `ob sync-setup` in the persisted config dir) and no explicit command is given, the entry point SHALL print the bootstrap instructions once and then poll for config rather than idling forever. As soon
as a vault is configured — i.e. an operator has run the explicit `bootstrap`
against the running container through to `sync-setup` — the entry point SHALL start
continuous sync itself (`ob sync --path "$VAULT_PATH" --continuous`) without a
manual container restart. The poll interval SHALL default to a few seconds and
SHALL be overridable via an environment variable. The entry point SHALL NOT
auto-run bootstrap: it only auto-starts sync once config exists, preserving the
explicit-only bootstrap contract (a detected TTY must not trigger an interactive
login). The existing branches — explicit `bootstrap` arg / `BOOTSTRAP` env,
explicit passthrough command, and already-bootstrapped → continuous sync — SHALL
be unchanged.

#### Scenario: Idle entry point begins syncing after bootstrap without a restart

- **WHEN** the sidecar starts with no config and no explicit command, an operator
  then runs the explicit `bootstrap` against the running container through to
  `sync-setup`
- **THEN** the entry point detects the config on its next poll and execs
  `ob sync --path "$VAULT_PATH" --continuous`, with no manual container restart

#### Scenario: Instructions are printed once, then the loop idles quietly

- **WHEN** the sidecar starts un-bootstrapped
- **THEN** the bootstrap instructions are printed a single time
- **AND** the entry point sleeps the poll interval between `is_bootstrapped`
  checks rather than executing `sleep infinity`

#### Scenario: Poll interval is overridable

- **WHEN** the poll-interval environment variable is set
- **THEN** the entry point waits that interval between config checks
- **AND** when it is unset the entry point uses its built-in default of a few
  seconds

#### Scenario: Bootstrap is never auto-run

- **WHEN** the sidecar is idle and un-bootstrapped, even with a TTY attached
- **THEN** the entry point only ever auto-starts sync after config appears
- **AND** it never invokes `bootstrap` itself

#### Scenario: Existing start branches are preserved

- **WHEN** a `bootstrap` arg / `BOOTSTRAP` env, an explicit passthrough command,
  or an already-populated config dir is present at start
- **THEN** the entry point behaves exactly as before — interactive bootstrap, the
  verbatim command, or continuous sync respectively — without entering the poll
  loop

#### Scenario: Login alone does not start sync

- **WHEN** an operator's interactive `bootstrap` has completed `ob login` but not
  yet `sync-setup`, so the config dir holds a credential and no configured vault
- **THEN** the idle entry point keeps polling and does not start `ob sync`
- **AND** the operator's interactive bootstrap session is not interrupted by a
  sync failure or a container restart

### Requirement: Bootstrap supports a destructive --reset for account switching

The bootstrap command SHALL accept a `--reset` flag that wipes the persisted `ob`
configuration and sync state before running the normal bootstrap flow, so an
operator can switch the sidecar to a different Obsidian account in place. Because
the wipe discards credentials and sync state, `--reset` SHALL prompt for explicit
confirmation and abort without deleting anything if confirmation is not given. The
config location SHALL be derived the same way the entry point derives it
(`${HOME:-/home/ob}/.config/obsidian-headless`) and the path SHALL be guarded
(non-empty, not `/`, an existing directory) before any removal. After a confirmed
wipe the command SHALL fall through to the unchanged login → sync-setup → status
flow, including the hidden end-to-end password read. With no arguments the command
SHALL behave exactly as before; an unrecognised flag SHALL print a short usage
message and exit non-zero.

#### Scenario: Reset wipes config then bootstraps a fresh account

- **WHEN** an operator runs `bootstrap --reset` against a sidecar already
  configured for one account and confirms the prompt
- **THEN** the persisted config/state under the config directory is removed
- **AND** the command then runs the normal `ob login` → `sync-setup` → status flow
  so a different account/vault can be configured

#### Scenario: Reset requires explicit confirmation

- **WHEN** `bootstrap --reset` prompts for confirmation and the operator answers
  with anything other than the expected confirmation
- **THEN** nothing is deleted and the command exits without changing the config

#### Scenario: Config path is guarded before removal

- **WHEN** `--reset` is about to wipe the config directory
- **THEN** it removes only contents under the resolved config directory and never
  runs against an empty path or `/`

#### Scenario: No-arg bootstrap is unchanged

- **WHEN** `bootstrap` is run with no arguments
- **THEN** it runs the existing login → sync-setup → status flow with no wipe and
  no confirmation prompt

#### Scenario: Unknown flag errors with usage

- **WHEN** `bootstrap` is run with an unrecognised flag
- **THEN** it prints a short usage message and exits non-zero without logging in

### Requirement: Entry point dispatches the run mode explicitly

The sidecar entry point SHALL choose what to run from an explicit command and the
bootstrap state, and SHALL NOT ever auto-run bootstrap. An explicit `bootstrap`
argument or a set `BOOTSTRAP` environment variable SHALL run the interactive
bootstrap (the `bootstrap` arg forwarding any remaining arguments, e.g. `--reset`).
Any other explicit command SHALL be exec'd verbatim as a passthrough escape hatch,
without being second-guessed. With no explicit command the entry point SHALL make a
four-way start decision: bootstrap when requested; otherwise the verbatim command;
otherwise continuous sync when already bootstrapped; otherwise idle-and-poll when not
yet bootstrapped. Bootstrap SHALL remain explicit-only and SHALL NOT be triggered by
a detected TTY, because compose's `tty: true` makes stdin a TTY even with nobody
attached and would hang at the `ob login` prompt.

#### Scenario: Explicit bootstrap request runs bootstrap

- **WHEN** the entry point is invoked with a `bootstrap` argument, or with the
  `BOOTSTRAP` environment variable set
- **THEN** it runs the interactive bootstrap, forwarding any remaining arguments to
  it

#### Scenario: Any other explicit command is passed through verbatim

- **WHEN** the entry point is invoked with an explicit command that is not
  `bootstrap` (e.g. `sh`)
- **THEN** it execs that command verbatim without altering it

#### Scenario: No command falls through to the start decision

- **WHEN** the entry point is invoked with no explicit command
- **THEN** it runs continuous sync if a vault is already configured by `sync-setup`
- **AND** otherwise prints the bootstrap instructions and idles/polls rather than
  exiting or crash-looping

#### Scenario: Bootstrap is never auto-run on a TTY

- **WHEN** the entry point starts with no explicit command and a TTY attached
- **THEN** it does not start bootstrap; bootstrap runs only on an explicit
  `bootstrap` arg or `BOOTSTRAP` env

### Requirement: Config named volume inherits ob ownership

The sidecar image SHALL pre-create the `ob` config directory
(`/home/ob/.config/obsidian-headless`) as uid 10001 before the named `config`
volume is mounted there, so that a fresh named volume inherits `ob` ownership on
first use and no host-side chown is required for the sidecar's config volume.

#### Scenario: Fresh config volume is writable by ob

- **WHEN** the sidecar first starts with a fresh named `config` volume mounted at
  the `ob` config directory
- **THEN** the directory is owned by uid 10001 (`ob`) and `ob` can write its
  credentials and sync state without a host-side chown

### Requirement: Healthcheck asserts current sync liveness

The sidecar image `HEALTHCHECK` SHALL report unhealthy when continuous sync has
stopped making progress, including the case where the `ob` process is still
running. It SHALL derive its verdict from the freshness of the most recently
written per-vault `sync.log` under the `ob` config directory, because continuous
sync appends to that log on a fixed interval and stops appending the moment it
stalls, whereas the process itself, its configuration directory, and its local
change-tracking database all persist unchanged through a stall. The config
directory SHALL be derived the same way the entry point derives it. The check
SHALL require no package beyond what the image already installs, and SHALL NOT
depend on reaching the sync service over the network.

#### Scenario: Actively syncing sidecar is healthy

- **WHEN** the sidecar is running continuous sync and has written to its
  `sync.log` within the freshness window
- **THEN** the healthcheck command succeeds (exit 0)

#### Scenario: Wedged but running sync reports unhealthy

- **WHEN** the `ob` process is still alive but has written nothing to its
  `sync.log` for longer than the freshness window
- **THEN** the healthcheck command fails (non-zero exit)
- **AND** the failure output names the observed age and the threshold

#### Scenario: Un-bootstrapped sidecar still reports unhealthy

- **WHEN** the sidecar has no `ob` configuration, and therefore no `sync.log`
- **THEN** the healthcheck command fails (non-zero exit), preserving the
  behaviour of the previous config-directory check

#### Scenario: Most recently active vault decides the verdict

- **WHEN** the config directory holds sync state for more than one vault
- **THEN** the healthcheck uses the newest `sync.log` across them

#### Scenario: Start-up is not mistaken for a stall

- **WHEN** the container has only just started and has not yet written its first
  log line
- **THEN** the configured start period suppresses the failure rather than
  counting it toward the retry budget

### Requirement: Freshness window is configurable

The freshness window SHALL default to a value that tolerates several missed log
intervals without flapping, and SHALL be overridable via an environment
variable, following the same convention as the entry point's existing poll
interval. A shorter window SHALL make the check stricter and a longer one more
tolerant, with no rebuild required.

#### Scenario: Default window tolerates a missed interval

- **WHEN** a single expected log write is late but sync is otherwise progressing
- **THEN** the healthcheck still succeeds

#### Scenario: Override is honoured

- **WHEN** the freshness-window environment variable is set to a value shorter
  than the observed log age
- **THEN** the healthcheck fails, showing the override took effect

### Requirement: Optional nested sidecar syncs one folder to its own remote

The stack SHALL offer an optional `obsidian-sync-nested` service, gated behind the
Compose profile `nested`, that runs the sidecar image against one folder of the
vault and syncs it to a separate remote vault. It SHALL mount the same vault
working tree as the main sidecar, take the folder from `NESTED_SYNC_SUBPATH`
(relative to the vault root), persist its `ob` state on its own named volume,
start after the main sidecar, and run with settings (`.obsidian`) sync off unless
`NESTED_SYNC_CONFIGS` says otherwise.

#### Scenario: Nested service is off by default

- **WHEN** `docker compose config` is run without the `nested` profile
- **THEN** the resolved services do not include `obsidian-sync-nested`

#### Scenario: Nested service targets the folder with its own state

- **WHEN** `docker compose --profile obsidian --profile nested config` is run with
  `NESTED_SYNC_SUBPATH` set and `NESTED_SYNC_CONFIGS` unset
- **THEN** `obsidian-sync-nested` has `VAULT_PATH` set to that folder inside the
  vault, a config volume distinct from the main sidecar's, and settings sync off

#### Scenario: Nested service starts after the main sidecar

- **WHEN** the `nested` profile is selected
- **THEN** `obsidian-sync-nested` depends on `obsidian-sync`

### Requirement: Nested sidecar refuses a path outside the vault

When `NESTED_PARENT` is set, the entry point and `bootstrap` SHALL refuse to run,
with a reason, unless `VAULT_PATH` is an existing directory strictly inside
`NESTED_PARENT`. When `NESTED_PARENT` is unset the check SHALL do nothing.

#### Scenario: Empty subpath is refused

- **WHEN** `NESTED_PARENT` is set and `VAULT_PATH` resolves to `NESTED_PARENT`
  itself
- **THEN** the sidecar exits with a message naming both paths and does not sync

#### Scenario: Path outside the vault is refused

- **WHEN** `VAULT_PATH` resolves outside `NESTED_PARENT` (e.g. via `../`)
- **THEN** the sidecar exits with a message and does not sync

#### Scenario: Main sidecar unaffected

- **WHEN** `NESTED_PARENT` is unset
- **THEN** the entry point and `bootstrap` behave exactly as before

### Requirement: Sidecar applies optional sync settings

`bootstrap` SHALL use `SYNC_DEVICE_NAME` as the device name, defaulting to
`headless`. When `SYNC_CONFIGS` or `SYNC_FILE_TYPES` is set, including set to an
empty value, the entry point SHALL apply it with `ob sync-config` before every
`ob sync` start, and `bootstrap` SHALL apply it after `sync-setup`. If applying
fails, the entry point SHALL exit without syncing. When either is unset, that
setting SHALL be left at `ob`'s current value.

#### Scenario: Settings applied when set

- **WHEN** `bootstrap` runs with `SYNC_CONFIGS` set to an empty value
- **THEN** `ob sync-status` afterwards reports config syncing disabled

#### Scenario: Settings applied before an idle sidecar starts sync

- **WHEN** an idle sidecar with `SYNC_CONFIGS` set detects a completed `sync-setup`
- **THEN** it applies the setting before starting `ob sync`

#### Scenario: Defaults kept when unset

- **WHEN** `bootstrap` runs with none of the three variables set
- **THEN** the device name is `headless` and `ob`'s default settings are unchanged

### Requirement: Compose passes sync settings to each sidecar

The Compose file SHALL pass `SYNC_CONFIGS` and `SYNC_FILE_TYPES` to the main
sidecar only when they are set in the environment, leaving them unset in the
container otherwise. It SHALL set the nested sidecar's `SYNC_CONFIGS` from
`NESTED_SYNC_CONFIGS`, defaulting to empty, and its `SYNC_FILE_TYPES` from
`NESTED_SYNC_FILE_TYPES`, defaulting to `image,audio,video,pdf`. Both defaults
SHALL apply only when the variable is unset, so an empty value reaches the
container as empty.

#### Scenario: Main sidecar settings stay unset

- **WHEN** neither `SYNC_CONFIGS` nor `SYNC_FILE_TYPES` is set in the environment
- **THEN** the main sidecar's container has neither variable set

#### Scenario: Main sidecar settings pass through

- **WHEN** `SYNC_CONFIGS` is set to an empty value and `SYNC_FILE_TYPES` to
  `image,pdf`
- **THEN** the main sidecar's container has `SYNC_CONFIGS` set and empty, and
  `SYNC_FILE_TYPES=image,pdf`

#### Scenario: Nested defaults

- **WHEN** neither `NESTED_SYNC_CONFIGS` nor `NESTED_SYNC_FILE_TYPES` is set
- **THEN** the nested sidecar has `SYNC_CONFIGS` empty and
  `SYNC_FILE_TYPES=image,audio,video,pdf`

#### Scenario: Nested settings are independent of the main sidecar's

- **WHEN** `NESTED_SYNC_CONFIGS` is `app,hotkey`, `NESTED_SYNC_FILE_TYPES` is set
  to an empty value, and the main sidecar's variables hold other values
- **THEN** the nested sidecar has `SYNC_CONFIGS=app,hotkey` and `SYNC_FILE_TYPES`
  empty, and the main sidecar's values are unchanged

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
