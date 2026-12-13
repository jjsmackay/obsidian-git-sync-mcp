#!/usr/bin/env bash
#
# Health reporting for the obsidian-sync sidecar: the image HEALTHCHECK command.
#
# Runs `healthcheck` (the sync-freshness check), prints what it printed, and
# exits with its exit code. When that check passes and SYNC_HEARTBEAT_URL is
# set, it also sends one heartbeat to a push-style monitor (Uptime Kuma,
# Healthchecks.io and the like), so the verdict reaches something outside
# Docker. A wedged, stopped or un-bootstrapped sidecar sends nothing, and the
# monitor's silence alarm does the rest.
#
# The beat rides Docker's healthcheck interval (30s). There is no other clock.
#
# The heartbeat can never change the verdict: its exit code is ignored, and it
# is bounded well inside the HEALTHCHECK timeout so a hanging monitor cannot get
# this script killed. With SYNC_HEARTBEAT_URL unset or empty, output and exit
# code are exactly those of `healthcheck`.
#
# `healthcheck` itself stays network-free: run that by hand for a diagnosis
# that sends nothing. See obsidian-sync/README.md.
#
set -uo pipefail

output="$(healthcheck 2>&1)"
status=$?
printf '%s\n' "$output"

if [ "$status" -eq 0 ] && [ -n "${SYNC_HEARTBEAT_URL:-}" ]; then
  # heartbeat-ping gives up after 5s by itself; `timeout` is the backstop in
  # case node stalls before its own timer is armed.
  timeout -k 2 8 heartbeat-ping 2>&1 || true
fi

exit "$status"
