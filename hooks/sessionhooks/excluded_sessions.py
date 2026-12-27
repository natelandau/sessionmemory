"""Excluded sessions: remember that a session was opened in a folder on the exclude list.

The sweep runs after a session ends, when a worktree it was opened in can already be
deleted. Git cannot say which repository a deleted folder belonged to, so the exclude list
no longer matches it. SessionStart records the answer while the folder still exists.

A record is one empty file named for its session, in the machine-local state root. It names
neither the folder nor the entry.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import TYPE_CHECKING

from sessionhooks import log
from sessionhooks.failed_sweeps import KEEP_SECONDS
from sessionhooks.store import state_root

if TYPE_CHECKING:
    from collections.abc import Mapping

_log = log.logger("excluded_sessions")

FOLDER_NAME = "excluded-sessions"


def _record_path(session_id: str, *, env: Mapping[str, str]) -> Path | None:
    """The session's record, or None when its id cannot name a file."""
    if not session_id or Path(session_id).name != session_id:
        return None
    return state_root(env) / FOLDER_NAME / session_id


def record(session_id: str, *, env: Mapping[str, str]) -> None:
    """Remember an excluded session, and drop records older than any sweep retry."""
    path = _record_path(session_id, env=env)
    if path is None:
        _log.warning("excluded session not recorded: unusable session id %r", session_id)
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        for earlier in path.parent.iterdir():
            if time.time() - earlier.stat().st_mtime > KEEP_SECONDS:
                earlier.unlink(missing_ok=True)
    except OSError:
        _log.exception("excluded session not recorded, or old records not removed: %s", path)


def is_recorded(session_id: str, *, env: Mapping[str, str]) -> bool:
    """Whether the session was recorded as excluded."""
    path = _record_path(session_id, env=env)
    return path is not None and path.is_file()
