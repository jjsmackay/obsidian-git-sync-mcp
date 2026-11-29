# Proposal

## Why

`VAULT_MCP_EXTENSIONS` loads an extension that is already installed, but the
image this repo builds installs only this package. The README's answer is a
derived image built on the published one. That does not help a deployment that
builds from this repo's Compose file, where the `mcp` service is `build: .`:
it has no place to add a package, so naming an extension there refuses the boot.
Such a deployment has to fork the Dockerfile or stop tracking this repo.

## What Changes

- The `Dockerfile` takes a build argument, `EXTRA_PACKAGES`: a space-separated
  list of requirement specifiers installed after this package. Empty, which is
  the default, installs nothing and the image is as it is today.
- The build accepts an optional BuildKit secret, `extra_packages_git_token`. When
  it is present and non-empty, `git` uses it to read `https://github.com/`
  repositories for that one install step. It is never a build argument and is
  never written to a layer.
- The Compose `mcp` service passes `MCP_EXTRA_PACKAGES` as the argument and
  `MCP_EXTRA_PACKAGES_GIT_TOKEN` as the secret, both from the environment or
  `.env`. Unset, the build resolves as before.
- Installing a package loads nothing. `VAULT_MCP_EXTENSIONS` is still the only
  way an extension loads, so the opt-in rule in `extension-hosting` is unchanged.

## Capabilities

### New Capabilities

_None._

### Modified Capabilities

- `container-deployment`: a new requirement for the optional extra packages at
  image build.

## Impact

- `Dockerfile` — one `ARG` and one conditional `RUN`.
- `docker-compose.yml` — the `mcp` build block gains `args` and `secrets`, and a
  top-level `secrets` entry is added.
- `.env.example`, `README.md` — the two variables, commented out in the example
  so copying it as-is changes nothing.
- No runtime code change. The published images are built with no argument and
  no secret, so they are unchanged. `MCP_EXTRA_PACKAGES_GIT_TOKEN` set in `.env`
  also reaches the running container, because the service reads `.env` as its
  `env_file`; a deployment that minds that sets it in the build environment
  instead.
