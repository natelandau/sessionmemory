"""Failed sweeps: remember each session a sweep could not record, until one does.

A sweep fails after its session is over, so nobody is watching: a rejected API key or a
reached spend limit would lose the session's memory with only a log line to show for it.
Each failure is one file, named for its session, in the project's machine-local state
directory. It holds where the transcript is and never what it says.

SessionStart shows each failure once, and again if a promised retry will no longer happen.
The sweep worker retries those that used no tokens when a later session ends, and the file
goes when a sweep of that session finishes, automatic or by hand.
"""

from __future__ import annotations

import contextlib
import json
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from sessionhooks import log
from sessionhooks.store import write_atomic

if TYPE_CHECKING:
    from collections.abc import Iterable

_log = log.logger("sweep")

FOLDER_NAME = "failed-sweeps"
# A monthly spend limit can block every sweep for a whole month, and Claude Code deletes
# transcripts after 30 days by default.
KEEP_SECONDS = 31 * 24 * 60 * 60
# Every session end can retry, and a blocked key would fail each one.
RETRY_GAP_SECONDS = 60 * 60


@dataclass(frozen=True, slots=True)
class FailedSweep:
    """One session whose sweep failed, with what a later process needs to try again."""

    session_id: str
    transcript_path: str
    cwd: str
    reason: str
    # The session's commits. A retry cannot count them, since later sessions add their own.
    changes: str
    failed_at: float
    last_attempt: float
    retry: bool


def existing_folder(cwd: str, root: Path | None) -> str:
    """The session's folder, or the project's checkout once a worktree is deleted."""
    return str(root) if root is not None and not Path(cwd).is_dir() else cwd


def _last_written(transcript_path: str) -> float:
    """When the transcript last changed, or 0 when it cannot be read."""
    try:
        return Path(transcript_path).stat().st_mtime
    except OSError:
        return 0.0


class FailedSweeps:
    """The failed sweeps of one project; every operation fails open."""

    def __init__(self, state_dir: Path) -> None:
        self.folder = state_dir / FOLDER_NAME

    def _path(self, session_id: str) -> Path:
        return self.folder / f"{session_id}.json"

    def _announced_path(self, session_id: str) -> Path:
        # Kept beside the record rather than in it, so a session start marking a failure
        # as shown cannot write back a record the worker just cleared.
        return self.folder / f"{session_id}.announced"

    def record(self, failure: FailedSweep) -> None:
        """Save a failure, keeping the time of the session's first one.

        A session start shows it again only when the notice already shown no longer holds:
        it promised a retry, and there will be none.
        """
        if not failure.transcript_path or Path(failure.session_id).name != failure.session_id:
            _log.warning("failed sweep not kept: no transcript or an unusable session id")
            return
        earlier = self.load(failure.session_id)
        if earlier is not None:
            failure = replace(failure, failed_at=earlier.failed_at)
        path = self._path(failure.session_id)
        try:
            # A marker with no record is left when a session start marks a failure that the
            # worker cleared a moment before.
            if earlier is None or (earlier.retry and not failure.retry):
                self._announced_path(failure.session_id).unlink(missing_ok=True)
            self.folder.mkdir(parents=True, exist_ok=True)
            write_atomic(path, json.dumps(asdict(failure)).encode("utf-8"))
        except OSError:
            _log.exception("failed sweep not kept: could not write %s", path)

    def load(self, session_id: str) -> FailedSweep | None:
        """The session's failure, or None when it has none or its file is unreadable."""
        path = self._path(session_id)
        try:
            return FailedSweep(**json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, TypeError) as exc:
            _log.warning("failed sweep unreadable: %s: %s", path, exc)
            return None

    def clear(self, session_id: str) -> None:
        """Forget the session's failure; does nothing when it has none."""
        for path in (self._path(session_id), self._announced_path(session_id)):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)

    def all(self) -> list[FailedSweep]:
        """Every failure still worth keeping, least recently attempted first."""
        failures: list[FailedSweep] = []
        for path in self.folder.glob("*.json"):
            failure = self.load(path.stem)
            if failure is None:
                continue
            if time.time() - failure.failed_at > KEEP_SECONDS:
                _log.info("failed sweep forgotten: too old (session %s)", failure.session_id)
                self.clear(failure.session_id)
                continue
            failures.append(failure)
        return sorted(failures, key=lambda failure: failure.last_attempt)

    def retryable(self) -> list[FailedSweep]:
        """The failures due another try, least recently attempted first.

        Leaves out a session whose transcript was written recently: a person has resumed it,
        perhaps to sweep it by hand, and a retry would sweep it at the same time.
        """
        due = time.time() - RETRY_GAP_SECONDS
        return [
            failure
            for failure in self.all()
            if failure.retry
            and failure.last_attempt <= due
            and _last_written(failure.transcript_path) <= due
        ]

    def unannounced(self) -> list[FailedSweep]:
        """The failures no session start has shown yet."""
        return [f for f in self.all() if not self._announced_path(f.session_id).exists()]

    def mark_announced(self, failures: Iterable[FailedSweep]) -> None:
        """Keep these failures out of every later notice."""
        for failure in failures:
            path = self._announced_path(failure.session_id)
            try:
                path.touch()
            except OSError:
                _log.exception("could not mark a failed sweep as shown: %s", path)


def notice(failures: list[FailedSweep], *, root: Path | None) -> str:
    """The text a session start shows for these failures, or '' when there are none."""
    if not failures:
        return ""
    lines = [
        (
            "The memory sweep failed for earlier sessions in this project, so what they decided "
            "is not recorded yet. Tell the user, with the reason and how to record it:"
        ),
        "",
    ]
    for failure in failures:
        day = datetime.fromtimestamp(failure.failed_at).astimezone().strftime("%Y-%m-%d")
        then = (
            "It is tried again when a later session in this project ends."
            if failure.retry
            else "It is not tried again automatically."
        )
        lines.append(
            f"- Session {failure.session_id}, {day}, in {existing_folder(failure.cwd, root)}: "
            f"{failure.reason.rstrip('.')}. {then}"
        )
    lines += [
        "",
        (
            "To record one now, run `claude --resume <session id>` in its folder, then "
            "`/sessionmemory:sweep`."
        ),
    ]
    return "\n".join(lines)
