"""Container healthcheck for the ``mcp`` service: ``obsidian-git-sync-healthcheck``.

Two checks, in order:

1. The MCP port accepts a TCP connection (upstream serves no usable inbound
   health route, so this was the whole healthcheck before).
2. Optional push staleness: when ``VAULT_GIT_PUSH_STALE_AFTER`` is non-zero and
   git sync is pushing to a remote, fail once pushes have failed continuously
   for at least that long, judged from the worker's push-state record.

The signal is push success, not commit activity: in the outage this exists for,
local commits kept landing for two weeks while every push failed.

Off by default because some setups act on ``mcp`` health (stop routing to it,
restart it), which would turn a backup outage into an MCP outage. Detection is
not recovery either way: a restart can't fix a revoked credential.

Runs in its own short-lived process every 30 s, so it reads only env and the
record file and never touches git.
"""

from __future__ import annotations

import os
import socket
import time

from . import config, push_state
from .locks import format_age


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def check(now: float | None = None) -> tuple[bool, str]:
    """``(healthy, message)`` for the current container state."""
    port = int(os.environ.get("VAULT_MCP_PORT", "8420"))
    if not _port_open(port):
        return False, f"unhealthy: nothing listening on MCP port {port}"

    threshold = config.push_stale_after()
    if not threshold or not config.is_enabled() or not config.remote():
        return True, "ok: MCP port listening (push check off)"

    record = push_state.read(config.PUSH_STATE_PATH)
    if record is None:
        return True, "ok: MCP port listening, pushes not failing"

    now = time.time() if now is None else now
    age = now - record["failing_since"]
    detail = (
        f"pushes failing for {format_age(age)} "
        f"(threshold {format_age(threshold)}, "
        f"{record.get('attempts', '?')} attempts)"
    )
    if age >= threshold:
        return False, f"unhealthy: {detail}; last error: {record.get('last_error', '')}"
    return True, f"ok: MCP port listening, {detail}"


def main() -> int:
    healthy, message = check()
    print(message)
    return 0 if healthy else 1
