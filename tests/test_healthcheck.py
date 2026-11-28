"""The mcp container healthcheck and VAULT_GIT_PUSH_STALE_AFTER.

Spec: container-deployment -- "Healthcheck reports sustained push failure".
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time

import pytest

from obsidian_git_sync import config, healthcheck, push_state

NOW = 1_800_000_000.0


@pytest.fixture
def listening(monkeypatch):
    """A socket listening on an ephemeral port, wired in as VAULT_MCP_PORT."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        monkeypatch.setenv("VAULT_MCP_PORT", str(s.getsockname()[1]))
        yield


@pytest.fixture
def pushing(monkeypatch):
    """Git sync enabled, pushing to a remote, push check on at one hour."""
    monkeypatch.setattr(config, "VAULT_GIT_ENABLED", "true")
    monkeypatch.setattr(config, "VAULT_GIT_REMOTE", "origin")
    monkeypatch.setattr(config, "VAULT_GIT_PUSH_STALE_AFTER", "3600")


def _failing_for(seconds, now=NOW):
    push_state.write(
        config.PUSH_STATE_PATH,
        failing_since=now - seconds,
        attempts=7,
        last_error="remote: Invalid username or token.",
    )


def test_port_closed_is_unhealthy(monkeypatch, pushing):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # closed again once the block exits
    monkeypatch.setenv("VAULT_MCP_PORT", str(port))
    healthy, message = healthcheck.check(now=NOW)
    assert not healthy
    assert str(port) in message


def test_healthy_while_pushes_succeed(listening, pushing):
    assert healthcheck.check(now=NOW)[0]


def test_healthy_during_short_outage(listening, pushing):
    _failing_for(600)
    healthy, message = healthcheck.check(now=NOW)
    assert healthy
    assert "10m" in message


def test_unhealthy_after_sustained_outage(listening, pushing):
    _failing_for(3 * 3600 + 120)
    healthy, message = healthcheck.check(now=NOW)
    assert not healthy
    assert "pushes failing for 3h 2m" in message
    assert "threshold 1h" in message
    assert "Invalid username or token" in message


def test_exactly_at_threshold_is_unhealthy(listening, pushing):
    _failing_for(3600)
    assert not healthcheck.check(now=NOW)[0]


def test_push_check_off_at_zero(listening, pushing, monkeypatch):
    monkeypatch.setattr(config, "VAULT_GIT_PUSH_STALE_AFTER", "0")
    _failing_for(30 * 86400)
    assert healthcheck.check(now=NOW)[0]


def test_unset_defaults_to_off():
    """Read the real default in a clean interpreter, with the variable unset."""
    env = {k: v for k, v in os.environ.items() if k != "VAULT_GIT_PUSH_STALE_AFTER"}
    out = subprocess.run(
        [sys.executable, "-c",
         "from obsidian_git_sync import config; print(config.push_stale_after())"],
        env=env, capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert out == "0"


def test_disabled_extension_skips_push_check(listening, pushing, monkeypatch):
    monkeypatch.setattr(config, "VAULT_GIT_ENABLED", "")
    _failing_for(30 * 86400)
    assert healthcheck.check(now=NOW)[0]


def test_commit_only_skips_push_check(listening, pushing, monkeypatch):
    monkeypatch.setattr(config, "VAULT_GIT_REMOTE", "")
    _failing_for(30 * 86400)
    assert healthcheck.check(now=NOW)[0]


def test_missing_record_is_healthy(listening, pushing):
    assert not config.PUSH_STATE_PATH.exists()
    assert healthcheck.check(now=NOW)[0]


def test_unparsable_record_is_healthy(listening, pushing):
    config.PUSH_STATE_PATH.parent.mkdir(parents=True)
    config.PUSH_STATE_PATH.write_text("{not json")
    assert healthcheck.check(now=NOW)[0]


def test_main_exit_codes(listening, pushing, capsys):
    assert healthcheck.main() == 0
    _failing_for(30 * 86400, now=time.time())  # main() uses the real clock
    assert healthcheck.main() == 1
    assert "unhealthy" in capsys.readouterr().out


def test_invalid_env_falls_back_to_off(monkeypatch):
    monkeypatch.setattr(config, "VAULT_GIT_PUSH_STALE_AFTER", "abc")
    assert config.push_stale_after() == 0


# --- Startup validation ----------------------------------------------------------

@pytest.mark.parametrize("bad", ["abc", "-1", "1.5"])
def test_validate_rejects_bad_stale_after(gitsync_enabled, git_vault_dir, monkeypatch, bad):
    monkeypatch.setattr(config, "VAULT_GIT_PUSH_STALE_AFTER", bad)
    with pytest.raises(ValueError, match="VAULT_GIT_PUSH_STALE_AFTER"):
        config.validate_gitsync()


@pytest.mark.parametrize("good", ["0", "10800"])
def test_validate_accepts_stale_after(gitsync_enabled, git_vault_dir, monkeypatch, good):
    monkeypatch.setattr(config, "VAULT_GIT_PUSH_STALE_AFTER", good)
    config.validate_gitsync()  # must not raise
