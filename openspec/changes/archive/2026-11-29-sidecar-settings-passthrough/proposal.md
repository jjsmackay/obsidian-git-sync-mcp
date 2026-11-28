# Proposal

## Why

The sidecar image applies `SYNC_CONFIGS` and `SYNC_FILE_TYPES` on every sync
start, but the Compose file gives an operator no way to set them. The main
sidecar receives neither variable. The nested sidecar has `SYNC_CONFIGS`
hard-coded empty and no `SYNC_FILE_TYPES`, so a nested client that should carry
the folder's own settings, or attachments outside `ob`'s default types, needs a
hand-edited Compose file.

The nested sidecar also starts in no particular order relative to the main one,
and selecting the `nested` profile alone starts a nested client with no main
client beside it.

## What Changes

- Main sidecar: `SYNC_CONFIGS` and `SYNC_FILE_TYPES` pass through from the
  environment (or `.env`) only when set. Unset stays unset in the container, so
  `ob`'s current values are left alone, as today.
- Nested sidecar: `SYNC_CONFIGS` comes from `NESTED_SYNC_CONFIGS` and
  `SYNC_FILE_TYPES` from `NESTED_SYNC_FILE_TYPES`. Unset, they resolve to no
  settings sync (as today) and to `image,audio,video,pdf`, which is `ob`'s own
  default in `obsidian-headless` 0.0.14. Set to an empty value, each clears its
  setting.
- The nested sidecar `depends_on` the main sidecar, and the main sidecar joins
  the `nested` profile, so selecting `nested` always brings the main client and
  starts it first.

## Capabilities

### New Capabilities

_None._

### Modified Capabilities

- `obsidian-sync-sidecar`: profile membership of the main sidecar, the nested
  sidecar's settings and start order, and a new requirement for the Compose
  passthrough.

## Impact

- `docker-compose.yml` — environment of both sidecars, `depends_on`, profiles.
- `.env.example`, `obsidian-sync/README.md` — the four variables, commented out
  in the example so copying it as-is changes nothing.
- No image change. An existing deployment with none of the variables set
  resolves to the same container environment as before, except that the nested
  sidecar now has `SYNC_FILE_TYPES` set to `ob`'s default list.
