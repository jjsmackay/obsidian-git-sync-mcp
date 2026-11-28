"""Push-failure hardening: startup backlog push, diagnostic logging, push-state record.

Spec: git-worker -- "Commits left unpushed by an earlier run are pushed after
startup", "Push failures are logged with git's redacted diagnostic", "Repeated
push failures are logged as a streak", "The worker records how long pushes have
been failing".
"""

from __future__ import annotations

import json
import logging
import subprocess

from _helpers import git, make_worker, records, wait_until
from obsidian_git_sync import config, push_state
from obsidian_git_sync.events import EventQueue, SyncEvent
from obsidian_git_sync.git_ops import GitResult
from obsidian_git_sync.worker import _PUSH_REMINDER_INTERVAL, GitWorker, _push_diagnostic

AUTH_STDERR = (
    "remote: Invalid username or token.\n"
    "fatal: Authentication failed for 'https://bot:s3cret-tok@forge.example/v.git/'\n"
)


def _head(repo, ref="HEAD") -> str:
    return git(repo, "rev-parse", ref).strip()


class Clock:
    """Injectable monotonic + wall clock, advanced by hand."""

    def __init__(self, wall=1_800_000_000.0):
        self.mono = 1000.0
        self.wall = wall

    def advance(self, seconds):
        self.mono += seconds
        self.wall += seconds


def _failing_worker(vault, clock, *, stderr=AUTH_STDERR, state_path=None):
    """A remote-mode worker whose push always fails with ``stderr``; fetch fails too."""
    w = make_worker(
        EventQueue(), vault, remote="origin", branch="main", push_state_path=state_path
    )
    w._now = lambda: clock.mono
    w._wall = lambda: clock.wall
    w.git.fetch = lambda *a: GitResult(128, "", "offline")
    w.git.push = lambda *a: GitResult(128, "", stderr)
    return w


def _above_debug(caplog):
    return [r for r in caplog.records
            if r.name == "obsidian_git_sync.worker" and r.levelno > logging.DEBUG]


# --- 1. Startup backlog push (#5) ----------------------------------------------

def test_startup_pushes_backlog_without_any_event(git_remote_vault):
    """Commits an earlier run left unpushed go out in the first quiet window."""
    vault, bare = git_remote_vault
    (vault / "left-behind.md").write_text("x")
    git(vault, "add", "-A")
    git(vault, "commit", "-m", "committed by an earlier run")

    w = make_worker(EventQueue(), vault, remote="origin", branch="main")
    w.start()
    try:
        assert wait_until(lambda: _head(bare, "main") == _head(vault))
    finally:
        w.stop()


def test_startup_push_with_nothing_pending_leaves_remote_unchanged(git_remote_vault):
    vault, bare = git_remote_vault
    before = _head(bare, "main")

    w = make_worker(EventQueue(), vault, remote="origin", branch="main")
    assert w._unpushed is True
    w._maybe_push()

    assert w._unpushed is False
    assert _head(bare, "main") == before


def test_commit_only_mode_does_not_push_at_startup(git_remote_vault, monkeypatch):
    vault, _bare = git_remote_vault
    w = make_worker(EventQueue(), vault, remote="", branch="main")
    calls = []
    monkeypatch.setattr(w.git, "push", lambda *a: calls.append(a))

    assert w._unpushed is False
    w._maybe_push()
    assert calls == []


# --- 2. Diagnostic and streak logging (#6) -------------------------------------

def test_diagnostic_redacts_user_and_token():
    out = _push_diagnostic(AUTH_STDERR)
    assert "s3cret-tok" not in out and "bot" not in out
    assert "https://***@forge.example/v.git/" in out
    assert "remote: Invalid username or token." in out


def test_diagnostic_redacts_token_only_userinfo():
    out = _push_diagnostic("fatal: unable to access 'https://ghp_abc123@host/r/'")
    assert "ghp_abc123" not in out
    assert "https://***@host/r/" in out


def test_diagnostic_keeps_last_five_lines_joined():
    out = _push_diagnostic("\n".join(f"line {i}" for i in range(1, 9)) + "\n\n")
    assert out == "line 4 | line 5 | line 6 | line 7 | line 8"


def test_diagnostic_truncation_never_exposes_a_redacted_secret():
    secret = "S" * 600
    out = _push_diagnostic(f"fatal: https://user:{secret}@host/x")
    assert len(out) <= 500
    assert "SSS" not in out


def test_diagnostic_of_empty_stderr_is_explicit():
    assert _push_diagnostic("") == "(no output from git)"


def test_identical_failures_log_once_above_debug(git_remote_vault, caplog):
    vault, _ = git_remote_vault
    clock = Clock()
    w = _failing_worker(vault, clock)
    caplog.set_level(logging.DEBUG, logger="obsidian_git_sync.worker")

    for _ in range(3):
        w._maybe_push()
        clock.advance(10)

    loud = _above_debug(caplog)
    assert len(loud) == 1
    assert loud[0].levelno == logging.ERROR
    msg = loud[0].getMessage()
    assert "rc=128" in msg and "Invalid username or token" in msg
    assert "s3cret-tok" not in msg


def test_changed_error_logs_a_warning(git_remote_vault, caplog):
    vault, _ = git_remote_vault
    clock = Clock()
    w = _failing_worker(vault, clock)
    w._maybe_push()
    w.git.push = lambda *a: GitResult(
        128, "", "fatal: unable to access: Could not resolve host: forge.example"
    )
    w._maybe_push()

    assert [r.levelno for r in _above_debug(caplog)] == [logging.ERROR, logging.WARNING]
    assert "error changed" in _above_debug(caplog)[1].getMessage()
    assert "Could not resolve host" in _above_debug(caplog)[1].getMessage()


def test_long_streak_logs_hourly_reminder(git_remote_vault, caplog):
    vault, _ = git_remote_vault
    clock = Clock()
    w = _failing_worker(vault, clock)
    w._maybe_push()
    clock.advance(_PUSH_REMINDER_INTERVAL - 1)
    w._maybe_push()  # same error, not yet due -> debug
    clock.advance(2)
    w._maybe_push()  # reminder due

    loud = _above_debug(caplog)
    assert [r.levelno for r in loud] == [logging.ERROR, logging.WARNING]
    assert "failing for 1h, 3 attempts" in loud[1].getMessage()


def test_recovery_logs_once_at_info(git_remote_vault, caplog):
    vault, _ = git_remote_vault
    caplog.set_level(logging.INFO, logger="obsidian_git_sync.worker")
    clock = Clock()
    w = _failing_worker(vault, clock)
    w._maybe_push()
    clock.advance(120)
    w._maybe_push()

    w.git.push = lambda *a: GitResult(0, "", "")
    w._maybe_push()
    w._unpushed = True
    w._maybe_push()  # a second success is not another recovery

    infos = records(caplog, logging.INFO)
    assert len(infos) == 1
    assert "recovered after 2 failed attempts over 2m" in infos[0].getMessage()


def test_rejecting_remote_end_to_end(git_remote_vault, caplog):
    """A real push to a bare remote whose pre-receive hook rejects everything."""
    vault, bare = git_remote_vault
    hook = bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'rejected by test hook' >&2\nexit 1\n")
    hook.chmod(0o755)
    (vault / "a.md").write_text("x")

    w = make_worker(EventQueue(), vault, remote="origin", branch="main")
    w._handle_event(SyncEvent.mcp_write("created", ["a.md"]))
    w._maybe_push()

    errors = records(caplog, logging.ERROR)
    assert len(errors) == 1
    assert "rc=1" in errors[0].getMessage()
    assert "rejected by test hook" in errors[0].getMessage()
    assert w._unpushed is True


def test_push_cycle_timeout_counts_as_a_failure(git_remote_vault, tmp_path, caplog):
    """A hung fetch never reaches push's failure path; it must still start a streak."""
    vault, _ = git_remote_vault
    path = tmp_path / "push-state.json"
    w = make_worker(
        EventQueue(), vault, remote="origin", branch="main", push_state_path=path
    )

    def hang(*a):
        raise subprocess.TimeoutExpired("git", w.git.timeout)

    w.git.fetch = hang
    w._maybe_push()

    assert json.loads(path.read_text())["attempts"] == 1
    errors = records(caplog, logging.ERROR)
    assert len(errors) == 1 and "rc=timeout" in errors[0].getMessage()


def test_unexpected_push_cycle_error_counts_as_a_failure(git_remote_vault, tmp_path, caplog):
    """An error that isn't a git failure or timeout still starts a streak, quietly."""
    vault, _ = git_remote_vault
    path = tmp_path / "push-state.json"
    caplog.set_level(logging.DEBUG, logger="obsidian_git_sync.worker")
    w = make_worker(
        EventQueue(), vault, remote="origin", branch="main", push_state_path=path
    )

    def broken(*a):
        raise PermissionError(13, "Permission denied", "git")

    w.git.push = broken
    for _ in range(3):
        w._maybe_push()

    loud = _above_debug(caplog)
    assert len(loud) == 1
    assert loud[0].levelno == logging.ERROR
    assert "rc=exception" in loud[0].getMessage()
    assert "PermissionError" in loud[0].getMessage()
    assert loud[0].exc_info is not None  # traceback on the loud entry only
    assert all(r.exc_info is None for r in caplog.records if r.levelno == logging.DEBUG)
    assert json.loads(path.read_text())["attempts"] == 3


# --- 3. Push-state record (#7, worker side) ------------------------------------

def test_record_written_on_first_failure_kept_then_cleared(git_remote_vault, tmp_path):
    vault, _ = git_remote_vault
    path = tmp_path / "state" / "push-state.json"
    clock = Clock()
    w = _failing_worker(vault, clock, state_path=path)

    w._maybe_push()
    first = json.loads(path.read_text())
    assert first["failing_since"] == clock.wall
    assert first["attempts"] == 1
    assert "s3cret-tok" not in first["last_error"]

    clock.advance(_PUSH_REMINDER_INTERVAL + 1)
    w._maybe_push()
    assert json.loads(path.read_text())["failing_since"] == first["failing_since"]

    w.git.push = lambda *a: GitResult(0, "", "")
    w._maybe_push()
    assert not path.exists()


def test_restart_keeps_recorded_streak(git_remote_vault, tmp_path, caplog):
    vault, _ = git_remote_vault
    path = tmp_path / "push-state.json"
    push_state.write(path, failing_since=1_700_000_000.0, attempts=40, last_error="old")
    clock = Clock()

    w = _failing_worker(vault, clock, state_path=path)
    assert path.exists()  # construction leaves it alone
    w._maybe_push()

    record = json.loads(path.read_text())
    assert record["failing_since"] == 1_700_000_000.0
    assert record["attempts"] == 41
    # First failure in this process is still loud, and names the real duration.
    errors = records(caplog, logging.ERROR)
    assert len(errors) == 1 and "41 attempts" in errors[0].getMessage()


def test_commit_only_startup_removes_leftover_record(git_remote_vault, tmp_path):
    vault, _ = git_remote_vault
    path = tmp_path / "push-state.json"
    push_state.write(path, failing_since=1.0, attempts=1, last_error="x")

    make_worker(EventQueue(), vault, remote="", push_state_path=path)
    assert not path.exists()


def test_unwritable_record_is_fail_soft(git_remote_vault, tmp_path, caplog):
    vault, _ = git_remote_vault
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("")
    clock = Clock()
    w = _failing_worker(vault, clock, state_path=blocker / "push-state.json")

    w._maybe_push()  # must not raise
    clock.advance(_PUSH_REMINDER_INTERVAL + 1)
    w._maybe_push()

    assert w._push_streak.attempts == 2
    record_warnings = [m for m in (r.getMessage() for r in records(caplog, logging.WARNING))
                       if "could not update the push-state record" in m]
    assert len(record_warnings) == 1  # warned once, not per retry


def test_record_attempts_track_quiet_retries(git_remote_vault, tmp_path):
    """Debug-only retries still update the count the healthcheck prints."""
    vault, _ = git_remote_vault
    path = tmp_path / "push-state.json"
    clock = Clock()
    w = _failing_worker(vault, clock, state_path=path)
    for _ in range(4):
        w._maybe_push()
        clock.advance(10)
    assert json.loads(path.read_text())["attempts"] == 4


def test_commits_and_sweeps_never_touch_the_record(git_remote_vault, tmp_path):
    vault, _ = git_remote_vault
    path = tmp_path / "push-state.json"
    clock = Clock()
    w = _failing_worker(vault, clock, state_path=path)
    w._maybe_push()
    before = path.read_text()

    (vault / "a.md").write_text("x")
    w._handle_event(SyncEvent.mcp_write("created", ["a.md"]))
    (vault / "b.png").write_bytes(b"\x89PNG")
    w._handle_event(SyncEvent.sync_sweep(trigger="timer"))

    assert len(git(vault, "log", "--oneline").splitlines()) == 3
    assert path.read_text() == before


def test_from_config_wires_push_state_path(gitsync_enabled, git_remote_vault, monkeypatch,
                                           push_state_in_tmp):
    monkeypatch.setattr(config, "VAULT_GIT_REMOTE", "origin")
    vault, _ = git_remote_vault
    w = GitWorker.from_config(EventQueue(), vault)
    assert w._push_state_path == push_state_in_tmp
