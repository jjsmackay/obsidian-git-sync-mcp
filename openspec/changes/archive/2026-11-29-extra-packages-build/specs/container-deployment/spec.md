# Spec Delta

## ADDED Requirements

### Requirement: Image build takes optional extra packages

The `Dockerfile` SHALL accept a build argument `EXTRA_PACKAGES`, a
space-separated list of requirement specifiers, and install them after this
package. When the argument is empty or absent the build SHALL install nothing
extra. The build SHALL accept an optional BuildKit secret
`extra_packages_git_token` and, when it is present and non-empty, use it to read
`https://github.com/` repositories during that install step only. The token
SHALL NOT be a build argument and SHALL NOT be written to an image layer. The
Compose `mcp` service SHALL pass `MCP_EXTRA_PACKAGES` as the argument and
`MCP_EXTRA_PACKAGES_GIT_TOKEN` as the secret, and SHALL build with neither set.
An installed package SHALL NOT be loaded unless `VAULT_MCP_EXTENSIONS` names it.

#### Scenario: Default build is unchanged

- **WHEN** the image is built with no `EXTRA_PACKAGES` argument and no secret
- **THEN** the build succeeds and no package beyond this one and its
  dependencies is installed

#### Scenario: Extra package is installed

- **WHEN** the image is built with `EXTRA_PACKAGES` naming a public package
- **THEN** that package is importable in the built image, which still runs as
  the non-root user

#### Scenario: Private repository needs the token

- **WHEN** `EXTRA_PACKAGES` names a package in a private GitHub repository and no
  secret is supplied
- **THEN** the build fails

#### Scenario: Token is not kept

- **WHEN** the image is built with `EXTRA_PACKAGES` naming a package in a private
  GitHub repository and the secret supplied
- **THEN** the package is installed and the token appears in neither the image
  history nor the image filesystem

#### Scenario: Compose builds with nothing set

- **WHEN** `docker compose build mcp` is run with neither
  `MCP_EXTRA_PACKAGES` nor `MCP_EXTRA_PACKAGES_GIT_TOKEN` set
- **THEN** the build succeeds and resolves an empty `EXTRA_PACKAGES`
