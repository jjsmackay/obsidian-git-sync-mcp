# Runs the upstream obsidian-web-mcp server with our GitSyncExtension loaded.
# Upstream publishes no image, so we build from the Python slim base.
FROM python:3.12-slim

# git: the sync worker shells out to it at runtime, and the build resolves the
#      upstream server dependency (a git+https reference until PR #62 merges).
# ca-certificates: TLS trust for the git fetch over https.
# openssh-client: git's SSH transport needs an `ssh` binary on PATH. It is only a
#      Recommends of `git`, so --no-install-recommends drops it; without it the SSH
#      deploy-key credential path fails. The token-in-https-URL path does not need it.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates openssh-client \
    && rm -rf /var/lib/apt/lists/*

# uv matches the workspace tooling convention; install into the system env.
RUN pip install --no-cache-dir uv

WORKDIR /app

# Copy the project source (respecting .dockerignore) and install it. This pulls
# the upstream obsidian-web-mcp (from its git branch) and ruamel.yaml.
COPY . .
RUN uv pip install --system .

# Optional: extra Python packages for the image, e.g. an extension to name in
# VAULT_MCP_EXTENSIONS. Empty (the default) installs nothing and leaves the image
# as it was. A space-separated list of requirement specifiers with no spaces
# inside each one, e.g. "my-pkg==1.2" or "my-pkg@git+https://github.com/org/repo@<sha>".
# Installing a package loads nothing: an extension still has to be named in
# VAULT_MCP_EXTENSIONS.
#
# A private GitHub repository needs a read token. It comes in as a BuildKit
# secret, is used for this one step, and is never written to a layer. An empty
# or absent secret means anonymous access.
ARG EXTRA_PACKAGES=""
RUN --mount=type=secret,id=extra_packages_git_token,required=false \
    if [ -n "$EXTRA_PACKAGES" ]; then \
        token="$(cat /run/secrets/extra_packages_git_token 2>/dev/null || true)"; \
        if [ -n "$token" ]; then \
            export GIT_CONFIG_COUNT=1 \
                GIT_CONFIG_KEY_0="url.https://x-access-token:${token}@github.com/.insteadOf" \
                GIT_CONFIG_VALUE_0="https://github.com/"; \
        fi; \
        uv pip install --system --no-cache $EXTRA_PACKAGES; \
    fi

# Drop root: nothing here needs it, and the vault is a mounted volume.
RUN useradd --create-home --uid 10001 appuser

# Pre-create the OAuth-registry mount point owned by uid 10001. A fresh Docker
# named volume mounts root-owned; the server writes oauth_clients.json as uid
# 10001 with os.open(..., 0o600), which fails *silently* (best-effort save) on a
# root-owned dir — so the registry would never persist and redeploys would keep
# breaking connected clients (invalid_client). Baking the ownership into the
# image makes a fresh volume inherit it. Mirrors the sidecar's config-dir fix.
RUN install -d -o 10001 -g 10001 /data

USER appuser

# The MCP transport port (upstream default 8420; overridable via VAULT_MCP_PORT).
EXPOSE 8420

# Health: a TCP connect to the MCP port, plus an optional push-staleness check
# (VAULT_GIT_PUSH_STALE_AFTER, off by default). See healthcheck.py.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["obsidian-git-sync-healthcheck"]

# Our entry point: builds GitSyncExtension(), validates fail-closed, runs serve([ext]).
CMD ["obsidian-git-sync-mcp"]
