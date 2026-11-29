"""The single git-worker consumer thread -- the heart of the extension.

One daemon thread drains the ``EventQueue`` and performs ALL git work; no other
thread touches git, so the flock the bobsidian origin used is replaced by
structural single-thread serialisation. The loop blocks on
``events.get(timeout=debounce)``:

- an event wakes it -> it commits IMMEDIATELY (granular history) and marks that
  there are unpushed commits;
- a ``queue.Empty`` (the queue has been quiet for the debounce window) OR a
  push that is overdue past ``push_max_interval`` -> it pushes the accumulated
  commits.

Commit and push are decoupled: per-event commits keep history granular while
pushes batch and debounce. The push sequence ports the origin's invariants
exactly -- commit-local-first, ``fetch`` then ``rebase -X theirs origin/<branch>``,
``rebase --abort`` + log on failure (NEVER commit conflict markers), and an
offline-tolerant push (skip the rebase if fetch failed, still try the push).

Fail-soft everywhere except startup validation: every git call is wrapped, a
failure is logged and swallowed, the loop keeps running, and unpushed commits
retry on the next cycle. This is the upstream house rule applied to the worker.
"""

from __future__ import annotations

import logging
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import config, heartbeat, locks, push_state, stamping
from .credential_helper import HELPER_NAME
from .events import MCP_WRITE, SYNC_SWEEP, EventQueue
from .git_ops import GitOps

logger = logging.getLogger(__name__)

# A push-failure streak whose error hasn't changed logs at debug, plus a warning
# reminder at most this often, so a long outage stays visible without one line
# per ~10 s retry.
_PUSH_REMINDER_INTERVAL = 3600.0

# git's useful line comes last ("remote: Invalid username or token", "fatal:
# Authentication failed for ..."), so the diagnostic keeps the tail.
_DIAGNOSTIC_LINES = 5
_DIAGNOSTIC_MAX_CHARS = 500

# The userinfo part of any URL: "https://user:token@host" -> "https://***@host".
_URL_USERINFO = re.compile(r"([a-z][a-z0-9+.-]*://)[^/\s@]+@", re.IGNORECASE)


def _push_diagnostic(stderr: str) -> str:
    """git's error output reduced to one bounded, credential-free log fragment.

    The last few non-empty lines joined with `` | ``, URL credentials redacted,
    then truncated. Redacting BEFORE truncating means a cut can never leave part
    of a secret behind.
    """
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    text = _URL_USERINFO.sub(r"\1***@", " | ".join(lines[-_DIAGNOSTIC_LINES:]))
    return text[:_DIAGNOSTIC_MAX_CHARS] or "(no output from git)"


@dataclass
class _PushStreak:
    """An unbroken run of failed pushes, cleared by the next successful one."""

    failing_since: float  # wall clock: the healthcheck reads it from another process
    attempts: int = 0
    last_error: str = ""
    # Monotonic time of the last entry logged above debug; None = nothing logged
    # yet in this process, so the next failure logs at error.
    last_logged: float | None = None


def _mcp_message(operation: str | None, paths: tuple[str, ...]) -> str:
    """Build an ``mcp: <op> <paths>`` commit message.

    A single path verbatim; otherwise the first three joined by ", " followed by
    ``(+N more)``. Mirrors the bobsidian origin's preview-with-truncation so the
    history reads the same.
    """
    if len(paths) == 1:
        summary = paths[0]
    else:
        preview = ", ".join(paths[:3])
        if len(paths) > 3:
            preview = f"{preview} (+{len(paths) - 3} more)"
        summary = preview
    return f"mcp: {operation} {summary}"


def _sweep_message() -> str:
    """Build a ``sync: auto <UTC-timestamp>`` message in ``YYYY-MM-DDTHH:MM:SSZ``.

    The timestamp is generated here (runtime code, not a workflow script, so
    ``datetime.now`` is fine) and matches the origin's ``date -u`` format exactly.
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return f"sync: auto {ts}"


class GitWorker:
    """The consumer thread: drains events, commits per event, pushes batched.

    Construct with the shared ``EventQueue`` and a ``GitOps`` (tests inject one
    against a tmp repo; production builds one from ``config``). ``start()`` spawns
    the daemon thread running ``run()``; ``stop()`` signals it, joins, and does a
    best-effort final flush.
    """

    def __init__(
        self,
        events: EventQueue,
        git: GitOps,
        *,
        remote: str = "",
        branch: str = "",
        push_debounce: float = 10.0,
        push_max_interval: float = 300.0,
        heartbeat_url: str = "",
        heartbeat_interval: float = 60.0,
        push_state_path: Path | None = None,
    ) -> None:
        self.events = events
        self.git = git
        # remote == "" -> commit-only mode (never push).
        self._remote = remote
        # branch == "" -> resolve the working tree's current branch lazily.
        self._branch = branch
        self._push_debounce = push_debounce
        self._push_max_interval = push_max_interval
        # heartbeat_url == "" -> no heartbeat (the default).
        self._heartbeat_url = heartbeat_url
        # Minimum spacing between beats, and the monotonic time of the last one
        # attempted (None = none yet, so the first eligible cycle beats at once).
        self._heartbeat_interval = heartbeat_interval
        self._last_beat: float | None = None

        # Where the push-failure streak is recorded for the healthcheck; None
        # records nothing (tests that don't exercise it).
        self._push_state_path = push_state_path
        # Set after a failed record write so a read-only /tmp warns once, not
        # on every retry; cleared by the next write that succeeds.
        self._push_state_broken = False

        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # Set when a commit is made and cleared on a successful push; the loop
        # pushes only when this is set, so a quiet idle queue never pushes.
        # Starts SET when a remote is configured: commits an earlier run failed
        # to push must not wait for a new vault edit, so the first quiet window
        # after startup always attempts a push (a no-op when nothing is pending).
        self._unpushed = bool(remote)
        # Monotonic-ish wall clock of the last successful push, to enforce the
        # max-interval guard under sustained load.
        self._last_push = self._now()
        # Cycle health: None while the last git-attempting cycle completed clean;
        # otherwise the failure code (rc, or "timeout") of the current degraded
        # streak. Only this thread reads or writes it, so no lock. Only a clean
        # cycle clears it -- an idle one (no git attempted) leaves it alone.
        self._degraded_rc: int | str | None = None
        # The current push-failure streak, or None while pushes succeed. Seeded
        # from an existing record so a restart doesn't hide an ongoing streak.
        self._push_streak: _PushStreak | None = None
        if remote:
            self._push_streak = self._load_push_streak()
        else:
            # Commit-only: nothing pushes, so a leftover record could only ever
            # report a false failure.
            self._update_push_state(None)

    @property
    def degraded(self) -> bool:
        """True when the most recent cycle that attempted git work failed.

        Distinguishes "nothing to commit" from "cannot commit", which look
        identical from outside: both leave the index empty and nothing pushed.
        """
        return self._degraded_rc is not None

    @staticmethod
    def _now() -> float:
        return time.monotonic()

    @staticmethod
    def _wall() -> float:
        return time.time()

    @classmethod
    def from_config(cls, events: EventQueue, vault) -> "GitWorker":
        """Build a worker from ``VAULT_GIT_*`` config (production path).

        Call only after ``validate_gitsync()`` has accepted the config -- the
        accessors parse here without re-checking.
        """
        # Wire the env-reading credential helper only when a token is configured;
        # otherwise leave git's credential resolution untouched (today's behaviour).
        git = GitOps(
            vault,
            author_name=config.author_name(),
            author_email=config.author_email(),
            credential_helper=HELPER_NAME if config.token() else None,
        )
        return cls(
            events,
            git,
            remote=config.remote(),
            branch=config.branch(),
            push_debounce=config.push_debounce(),
            push_max_interval=config.push_max_interval(),
            heartbeat_url=config.heartbeat_url(),
            heartbeat_interval=config.heartbeat_interval(),
            push_state_path=config.PUSH_STATE_PATH,
        )

    # --- Thread lifecycle --------------------------------------------------

    def start(self) -> None:
        """Spawn the daemon worker thread. Daemon so it never blocks process exit."""
        self._thread = threading.Thread(
            target=self.run, daemon=True, name="gitsync-worker"
        )
        self._thread.start()

    def run(self) -> None:
        """The consume-commit-push loop; exits when ``stop()`` sets the flag."""
        while not self._stop.is_set():
            try:
                event = self.events.get(timeout=self._push_debounce)
            except queue.Empty:
                # Queue quiet for the debounce window -> push window opens.
                self._maybe_push()
                continue

            self._handle_event(event)
            # A busy queue never goes quiet; the max-interval guard forces a push.
            if self._push_overdue():
                self._maybe_push()

    def stop(self) -> None:
        """Signal the loop to exit, join it, then do a best-effort final flush.

        Bounded by the git timeout. Safe to call if the thread never started.
        """
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=self.git.timeout + 5)
        # One last attempt to flush anything pending so shutdown loses no commits.
        # No heartbeat: the worker is stopping, and a hanging monitor must not
        # hold up shutdown.
        self._maybe_push(beat=False)

    # --- Event dispatch ----------------------------------------------------

    def _handle_event(self, event) -> None:
        """Dispatch one event by kind. Fail-soft: any error is logged + swallowed."""
        try:
            if event.kind == MCP_WRITE:
                self._handle_mcp_write(event)
            elif event.kind == SYNC_SWEEP:
                self._handle_sync_sweep(event)
        except Exception:
            logger.exception("git-worker failed handling a %s event", event.kind)

    def _handle_mcp_write(self, event) -> None:
        """Stage the event's paths and commit ``mcp: <op> <paths>`` if anything staged.

        Frontmatter stamping happens HERE, before staging, so the bumped
        ``modified`` lands in the same ``mcp:`` commit. Gated by
        ``VAULT_GIT_STAMP`` and skipped for deletes (there is no file to
        stamp). event.paths are vault-RELATIVE; the stamper needs absolute paths,
        so they are resolved against the worker's vault. Stamping is fail-soft
        (``stamp_paths`` never raises) -- a stamping failure must never stop the
        commit, so the write still stages and commits, just unstamped.
        """
        if not event.paths:
            return
        if config.stamp_enabled() and event.operation != "deleted":
            try:
                stamping.stamp_paths(
                    [self.git.vault / p for p in event.paths]
                )
            except Exception:
                logger.exception("git-worker stamping failed; committing unstamped")
        self._stage_and_commit(
            "mcp",
            lambda: self.git.add(event.paths),
            _mcp_message(event.operation, event.paths),
        )

    def _handle_sync_sweep(self, event) -> None:
        """``git add -A`` and commit ``sync: auto <ts>`` if the tree was dirty."""
        self._stage_and_commit("sweep", self.git.add_all, _sweep_message())

    def _stage_and_commit(self, label: str, stage, message: str) -> None:
        """Run ``stage()``, commit what it put in the index, record cycle health.

        A failed stage returns WITHOUT consulting ``has_staged()``: after a failed
        ``git add`` the index is empty, so the question would answer "nothing
        staged" -- the same answer a clean tree gives, which is exactly how a
        wedged worker used to pass for an idle one.

        A timed-out git command (logged in GitOps) is a failure too: a killed
        stage is how an orphaned index.lock starts. It is caught HERE so all
        three failure modes of a cycle share the ``<label> stage/commit`` naming.
        """
        step = "stage"
        try:
            staged = stage()
            if not staged.ok:
                self._record_failure(f"{label} stage", staged.rc)
                return
            if self.git.has_staged():
                step = "commit"
                result = self.git.commit(message)
                if not result.ok:
                    self._record_failure(f"{label} commit", result.rc)
                    return
                self._unpushed = True
        except subprocess.TimeoutExpired:
            self._record_failure(f"{label} {step}", "timeout")
            return
        self._record_clean()

    # --- Cycle health ------------------------------------------------------

    def _record_failure(self, what: str, code: int | str) -> None:
        """Mark the worker degraded, logging the transition rather than each repeat.

        Entering the degraded state, or a failure whose code differs from the
        current streak's, logs at warning. A repeat of the same code logs at
        debug: a stale lock with a ten-second cadence would otherwise write tens
        of thousands of identical lines, burying the one that matters.
        """
        prior = self._degraded_rc
        if code != prior:
            state = "degraded" if prior is None else f"still degraded, was rc={prior}"
            logger.warning(
                "git-worker %s failed (rc=%s); worker %s%s",
                what, code, state, self._lock_note(),
            )
        else:
            logger.debug("git-worker %s failed (rc=%s); worker still degraded", what, code)
        self._degraded_rc = code

    def _lock_note(self) -> str:
        """``; lock present: index.lock (age 12m)`` when a git lock exists, else "".

        Names the likely cause of a failure without touching it: locks are only
        ever removed by the startup sweep, never while the worker runs.
        """
        present = locks.describe_present(self.git.git_dir())
        return f"; lock present: {present}" if present else ""

    def _record_clean(self) -> None:
        """Clear the degraded state after a cycle whose git commands all succeeded."""
        if self._degraded_rc is not None:
            logger.info(
                "git-worker recovered: cycle completed cleanly (was rc=%s)",
                self._degraded_rc,
            )
        self._degraded_rc = None

    # --- Push policy -------------------------------------------------------

    def _push_overdue(self) -> bool:
        """True once ``push_max_interval`` has elapsed since the last push."""
        return self._now() - self._last_push >= self._push_max_interval

    def _resolve_branch(self) -> str | None:
        """The branch to push: the configured one, else the current branch."""
        if self._branch:
            return self._branch
        return self.git.current_branch()

    def _maybe_push(self, *, beat: bool = True) -> None:
        """One push cycle: push anything unpushed, then beat if the cycle ended clean.

        No-op when no remote is configured (commit-only mode). With nothing
        unpushed there is no push, but the cycle still counts for the heartbeat.
        Fail-soft: any git failure is logged + swallowed, the ``_unpushed`` flag
        stays set, and the commits retry next cycle.
        """
        if not self._remote:
            return
        if self._unpushed:
            self._attempt_push()
        if beat:
            self._maybe_beat()

    def _attempt_push(self) -> None:
        """Run one push attempt, turning anything that stops it into a failed push."""
        try:
            self._push_once()
        except subprocess.TimeoutExpired:
            # A wedged fetch/rebase/push (GitOps logged the timeout). It counts as
            # a failed push: a blackholed network hangs every cycle here and never
            # reaches push's own failure path. Retry next cycle.
            self._record_push_failure(
                "timeout", f"git timed out after {self.git.timeout}s"
            )
        except Exception as exc:
            # Anything else that stops the cycle (git missing or not executable,
            # an OSError from the subprocess layer, a bug here) is a failed push
            # too: otherwise it never starts a streak, so the healthcheck stays
            # blind, and it logs a traceback on every retry. The traceback goes
            # with the streak's loud entries only.
            self._record_push_failure(
                "exception", f"{type(exc).__name__}: {exc}", exc_info=True
            )

    def _push_once(self) -> None:
        """One fetch -> rebase -X theirs -> push attempt; clear unpushed on success."""
        branch = self._resolve_branch()
        if branch is None:
            logger.warning("git-worker cannot resolve a branch to push; skipping")
            return

        # Fetch first. If it fails (offline), skip the rebase but still try to
        # push -- the origin script's offline-tolerant behaviour.
        if self.git.fetch(self._remote).ok:
            rebase = self.git.rebase_theirs(self._remote, branch)
            if not rebase.ok:
                # NEVER leave or commit conflict markers: abort and log.
                self.git.rebase_abort()
                logger.warning(
                    "git-worker rebase of %s/%s failed; aborted (manual "
                    "intervention may be required)",
                    self._remote,
                    branch,
                )

        push = self.git.push(self._remote, branch)
        if push.ok:
            self._unpushed = False
            self._last_push = self._now()
            self._record_push_success()
        else:
            # Logged + swallowed; commits stay unpushed and retry next cycle.
            self._record_push_failure(push.rc, push.stderr)

    # --- Heartbeat -----------------------------------------------------------

    def _maybe_beat(self) -> None:
        """Ping the heartbeat URL if this push cycle ended with nothing wrong.

        Eligible when nothing is owed to the remote and the worker is not
        degraded. Both are needed: a worker that cannot stage owes the remote
        nothing either. Every way a push can fail leaves ``_unpushed`` set, so
        the push-failure streak needs no separate check. Only called in remote
        mode (see ``_maybe_push``).

        At most one beat per ``heartbeat_interval``. The time is taken before
        the ping, so a monitor that is down is tried once per interval, not once
        per debounce window. ``ping()`` never raises.
        """
        if not self._heartbeat_url or self._unpushed or self.degraded:
            return
        now = self._now()
        if self._last_beat is not None and now - self._last_beat < self._heartbeat_interval:
            return
        self._last_beat = now
        heartbeat.ping(self._heartbeat_url)

    # --- Push-failure streak -------------------------------------------------

    def _load_push_streak(self) -> _PushStreak | None:
        """Resume a streak recorded by an earlier run, if there is one.

        An existing record means pushes were failing when the last run stopped:
        keep its start time so a restart can't reset the healthcheck's clock.
        """
        if self._push_state_path is None:
            return None
        record = push_state.read(self._push_state_path)
        if record is None:
            return None
        return _PushStreak(
            failing_since=record["failing_since"],
            attempts=int(record.get("attempts", 0)),
            last_error=str(record.get("last_error", "")),
        )

    def _record_push_failure(
        self, rc: int | str, stderr: str, *, exc_info: bool = False
    ) -> None:
        """Log a failed push as part of a streak, not as one line per attempt.

        Error for the streak's first failure in this process, warning when git's
        error changes or the hourly reminder is due, debug otherwise. The record
        the healthcheck reads is refreshed on every failure, so its attempt count
        and last error stay true (one small write per retry, during an outage only).
        """
        diagnostic = _push_diagnostic(stderr)
        now = self._now()
        streak = self._push_streak
        if streak is None:
            streak = self._push_streak = _PushStreak(failing_since=self._wall())
        streak.attempts += 1
        previous = streak.last_error
        streak.last_error = diagnostic
        self._update_push_state(streak)

        if streak.last_logged is None:
            level, note = logging.ERROR, ""
        elif diagnostic != previous:
            level, note = logging.WARNING, "error changed; "
        elif now - streak.last_logged >= _PUSH_REMINDER_INTERVAL:
            level, note = logging.WARNING, ""
        else:
            logger.debug(
                "git-worker push failed again (rc=%s, attempt %d)", rc, streak.attempts
            )
            return

        streak.last_logged = now
        logger.log(
            level,
            "git-worker push failed (rc=%s; %sfailing for %s, %d attempts): %s",
            rc,
            note,
            locks.format_age(self._wall() - streak.failing_since),
            streak.attempts,
            diagnostic,
            exc_info=exc_info,
        )

    def _record_push_success(self) -> None:
        """End any streak: log the recovery once and remove the record."""
        streak = self._push_streak
        if streak is None:
            return
        self._push_streak = None
        logger.info(
            "git-worker push recovered after %d failed attempts over %s",
            streak.attempts,
            locks.format_age(self._wall() - streak.failing_since),
        )
        self._update_push_state(None)

    def _update_push_state(self, streak: _PushStreak | None) -> None:
        """Write (or, for None, remove) the healthcheck's record. Fail-soft."""
        path = self._push_state_path
        if path is None:
            return
        try:
            if streak is None:
                push_state.clear(path)
            else:
                push_state.write(
                    path,
                    failing_since=streak.failing_since,
                    attempts=streak.attempts,
                    last_error=streak.last_error,
                )
        except OSError as exc:
            log = logger.debug if self._push_state_broken else logger.warning
            log("git-worker could not update the push-state record %s: %s", path, exc)
            self._push_state_broken = True
        else:
            self._push_state_broken = False
