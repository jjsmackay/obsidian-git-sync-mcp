# Tasks

## 1. Compose passthrough

- [ ] 1.1 Pass `SYNC_CONFIGS` and `SYNC_FILE_TYPES` to `obsidian-sync` by name
  only; verify `docker compose config` leaves them unset with nothing in the
  environment, and that a container started that way sees them as unset
- [ ] 1.2 Map `NESTED_SYNC_CONFIGS` and `NESTED_SYNC_FILE_TYPES` onto the nested
  sidecar with the unset-only defaults; verify unset, set and set-empty resolve
  as specified

## 2. Start order

- [ ] 2.1 Add `depends_on: obsidian-sync` to the nested sidecar and put the main
  sidecar in the `nested` profile; verify `--profile nested` alone resolves both
  sidecars and no profile resolves neither

## 3. Documentation

- [ ] 3.1 Document the variables in `.env.example` (commented out) and
  `obsidian-sync/README.md`
