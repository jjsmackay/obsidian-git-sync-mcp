# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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
