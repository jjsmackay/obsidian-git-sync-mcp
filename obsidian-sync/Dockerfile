# Obsidian Headless Sync sidecar.
#
# Runs the official `obsidian-headless` CLI (`ob`) headless, beside the mcp
# service, so Obsidian Sync keeps human devices (phone, desktop) in step while
# the headless host serves MCP and commits the working tree to git.
#
# `obsidian-headless` is an npm package (bin `ob` -> cli.js) with a native
# `better-sqlite3` dependency. We pin the version for reproducible builds.
FROM node:22-bookworm-slim

# Install obsidian-headless globally, pinned.
#
# better-sqlite3 path: PREBUILT. On node:22-bookworm-slim the install resolves a
# prebuilt better-sqlite3 binary via prebuild-install -- NO build toolchain is
# required. If a future version/base lacks a prebuilt binary, the install will
# fall back to compiling from source and fail for want of a compiler; in that
# case add the toolchain before the npm install, e.g.:
#
#   RUN apt-get update \
#       && apt-get install -y --no-install-recommends python3 make g++ \
#       && rm -rf /var/lib/apt/lists/*
#
# Confirmed at build time (obsidian-headless@0.0.14, better-sqlite3 12.11.1): the
# prebuilt path works, so the toolchain is intentionally omitted to keep the
# image slim.
# Bumping this pin: entrypoint.sh (is_bootstrapped) and healthcheck.sh both read
# ob's private on-disk layout (sync/<id>/config.json, sync/<id>/sync.log).
# Re-check both against the new version.
RUN npm install -g obsidian-headless@0.0.14 \
    && npm cache clean --force

# Run as a non-root user with a stable HOME so `ob` writes its config + sync
# state to a known, mountable path. On Linux `ob` uses
# $XDG_CONFIG_HOME || $HOME/.config, then ".../obsidian-headless" -- so with
# HOME=/home/ob the config dir is /home/ob/.config/obsidian-headless
# (credentials + per-vault state.db live there). The compose file mounts a named
# volume at exactly that path.
# Install the entry point + bootstrap + healthcheck scripts (root-owned,
# executable) before dropping privileges. The entry point decides whether to
# sync, bootstrap, or idle-and-instruct; `bootstrap` is the interactive one-time
# setup; `healthcheck` is the sync-freshness check, which `report` (the
# HEALTHCHECK below) wraps to add the optional `heartbeat-ping`. See each
# script's header and obsidian-sync/README.md.
COPY --chmod=0755 entrypoint.sh /usr/local/bin/entrypoint
COPY --chmod=0755 bootstrap.sh /usr/local/bin/bootstrap
COPY --chmod=0755 healthcheck.sh /usr/local/bin/healthcheck
COPY --chmod=0755 nested-guard.sh /usr/local/bin/nested-guard
COPY --chmod=0755 sync-settings.sh /usr/local/bin/sync-settings
COPY --chmod=0755 report.sh /usr/local/bin/report
COPY --chmod=0755 heartbeat-ping.js /usr/local/bin/heartbeat-ping

RUN useradd --create-home --uid 10001 ob
ENV HOME=/home/ob
USER ob
WORKDIR /home/ob

# Pre-create the config dir (as `ob`, so it is owned by uid 10001) BEFORE the
# named volume is mounted here. Docker copies an existing mount-target dir's
# ownership into a fresh named volume on first use; without this the volume
# mounts root-owned and `ob` cannot write its credentials/state. Creating it
# here makes the volume inherit `ob` ownership -- no host-side chown needed.
RUN mkdir -p /home/ob/.config/obsidian-headless

# Healthcheck asserts that sync is CURRENTLY progressing, via the freshness of
# `ob`'s sync.log -- see healthcheck.sh's header for the signal and the
# alternatives it rejects. The case it exists to catch is a wedged-but-running
# `ob`: the process stays alive, so neither a liveness probe nor
# `restart: unless-stopped` can see the failure. An un-bootstrapped sidecar
# still reports unhealthy (no config means no sync.log), preserving what the
# previous config-dir check signalled. Window: SYNC_STALE_AFTER, default 180s.
# The start period covers boot plus the first log write, not a full backlog --
# the log is written continuously while files move.
#
# The command is `report`: it runs `healthcheck`, keeps its output and exit
# code, and after a pass sends the optional heartbeat (SYNC_HEARTBEAT_URL). The
# timeout is 15s, not 5s, so a monitor that hangs is given up on (5s, 8s at the
# outside) before Docker kills the check and records a failure.
HEALTHCHECK --interval=30s --timeout=15s --start-period=120s --retries=3 \
    CMD report

# The entry point owns the run decision (sync / bootstrap / idle); no CMD needed.
# Until a one-time `bootstrap` (ob login + sync-setup) has populated the config
# volume, a headless `up -d` start idles with instructions rather than looping.
ENTRYPOINT ["entrypoint"]
