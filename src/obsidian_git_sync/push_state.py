"""The push-failure record shared by the worker (writer) and the healthcheck (reader).

The worker runs inside the server process; the container healthcheck is a
separate process, so worker state in memory is invisible to it. The worker
writes the current push-failure streak to a small JSON file instead, and
deletes it on a successful push: a missing file means "not failing".

Writes are atomic (temp file + ``os.replace``) so the reader never sees a
half-written file. Standard library only, so the healthcheck stays cheap.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def write(path: Path, *, failing_since: float, attempts: int, last_error: str) -> None:
    """Atomically write the streak record. Raises ``OSError`` on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"failing_since": failing_since, "attempts": attempts, "last_error": last_error}
    )
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(payload)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def clear(path: Path) -> None:
    """Remove the record; a no-op when there is none. Raises ``OSError`` on failure."""
    path.unlink(missing_ok=True)


def read(path: Path) -> dict | None:
    """The record, or None when it is missing or unreadable.

    Unreadable counts as "no record": a corrupt status file must not take down a
    working server, and the worker rewrites it on its next failed push.
    """
    try:
        data = json.loads(path.read_text())
        data["failing_since"] = float(data["failing_since"])
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return data

