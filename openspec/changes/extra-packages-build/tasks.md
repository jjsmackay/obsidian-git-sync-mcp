# Tasks

## 1. Image

- [ ] 1.1 Add the `EXTRA_PACKAGES` build argument and the conditional install
  step to the `Dockerfile`; verify a build with no argument installs nothing
  extra and still runs as the non-root user
- [ ] 1.2 Mount the optional `extra_packages_git_token` secret for that step;
  verify a private repository installs with it, fails without it, and that the
  token is in neither the image history nor the image filesystem

## 2. Compose

- [ ] 2.1 Pass `MCP_EXTRA_PACKAGES` and `MCP_EXTRA_PACKAGES_GIT_TOKEN` through
  the `mcp` build block; verify the build succeeds with neither set

## 3. Documentation

- [ ] 3.1 Document both variables in `.env.example` (commented out) and in the
  README's "Additional extensions" section
