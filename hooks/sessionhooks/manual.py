"""A sweep run by hand in the user's own session, in two halves around the agent's writes.

`ManualSweep.begin` renders the same prompt the detached worker runs and records the
project folder as it stands. The main agent then writes, and `ManualSweep.finish` runs
the worker's backstops on whatever changed since. The two halves are separate processes
with the agent's turn between them, so the record crosses as a state file in the
project's machine-local state directory. Each file is named for its session, since two
sessions in one project can sweep at once.

A successful `finish` is also what makes the session's transcript show a finished
manual sweep, which `transcript.window_since_manual_sweep` reads so the automatic sweep
covers only the work after it.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sessionhooks import log, snapshot, transcript
from sessionhooks.failed_sweeps import FailedSweeps
from sessionhooks.guard import Target, WriteGuard
from sessionhooks.sweep import Sweep, SweepJob, newest_messages

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sessionhooks.config import SessionMemoryConfig
    from sessionhooks.store import Store
    from sessionhooks.vaultcli import VaultCLI

_log = log.logger("manual")

STATE_PREFIX = "manual-sweep"
# A sweep that never reached `finish` leaves its files behind. No sweep runs this long.
ABANDONED_AFTER_SECONDS = 24 * 60 * 60
# Claude Code sets this in every Bash tool call's environment.
SESSION_ENV = "CLAUDE_CODE_SESSION_ID"


class ManualSweepError(Exception):
    """A manual sweep cannot start or be checked; the message says why."""


@dataclass(frozen=True, slots=True)
class Started:
    """What `begin` recorded for `finish` to compare against."""

    session_id: str
    target: Target
    before: dict[Path, str]
    local: dict[Path, bytes]

    def save(self, path: Path) -> None:
        """Write the record as JSON, creating the state directory when missing."""
        payload = {
            "session_id": self.session_id,
            "target": {
                "project_dir": str(self.target.project_dir),
                "learnings": str(self.target.learnings_dir),
                "backlog": str(self.target.backlog_path),
                "logs": str(self.target.logs_dir),
            },
            "before": {str(p): digest for p, digest in self.before.items()},
            "local": {str(p): base64.b64encode(b).decode() for p, b in self.local.items()},
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Started | None:
        """Read a record `save` wrote, or None when it is missing or unreadable."""
        try:
            payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
            target = Target.from_paths(payload["target"])
            if target is None:
                return None
            return cls(
                session_id=str(payload["session_id"]),
                target=target,
                before={Path(p): str(d) for p, d in payload["before"].items()},
                local={
                    Path(p): base64.b64decode(b)
                    # `local_md` is the key a record from an earlier plugin version uses.
                    for p, b in payload["local" if "local" in payload else "local_md"].items()
                },
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError, binascii.Error):
            return None


class ManualSweep:
    """One session's manual sweep: render the prompt, then check what the agent wrote."""

    def __init__(
        self,
        *,
        store: Store,
        config: SessionMemoryConfig,
        env: Mapping[str, str],
        cwd: Path,
        vault: VaultCLI | None = None,
        vault_root: Path | None = None,
    ) -> None:
        self.store = store
        self.config = config
        self.env = env
        self.cwd = cwd
        # `begin` runs the CLI and needs `vault`; `finish` only restores from git and
        # needs the root alone, which costs no version handshake to find.
        self.vault = vault
        self.vault_root = vault.root if vault else vault_root

    @property
    def state_path(self) -> Path:
        """Where `begin` leaves its record for `finish`."""
        return self.store.state_dir / f"{STATE_PREFIX}-{self._session_id()}.json"

    @property
    def earlier_messages_path(self) -> Path:
        """Where `begin` leaves the messages from before a compaction, until `finish`."""
        return self.store.state_dir / f"{STATE_PREFIX}-{self._session_id()}-earlier.txt"

    def _delete_abandoned_files(self) -> None:
        """Delete what sweeps that never finished left behind, sparing any still running."""
        cutoff = time.time() - ABANDONED_AFTER_SECONDS
        for path in self.store.state_dir.glob(f"{STATE_PREFIX}*"):
            # Another session's sweep can delete the same file first.
            with contextlib.suppress(FileNotFoundError):
                if path.stat().st_mtime < cutoff:
                    path.unlink()

    def _write_earlier_messages(self, messages: list[dict[str, str]]) -> None:
        """Write the messages under role headings, readable only by the user.

        Plain text rather than JSON, whose escaped newlines make single lines long
        enough for the Read tool to cut.
        """
        path = self.earlier_messages_path
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            for message in messages:
                file.write(f"### {message['role']}\n{message['text']}\n\n")

    def _session_id(self) -> str:
        session_id = self.env.get(SESSION_ENV, "").strip()
        if not session_id:
            msg = f"no session id: {SESSION_ENV} is unset, so this is not a Claude Code session"
            raise ManualSweepError(msg)
        return session_id

    def begin(self) -> str:
        """Render this session's sweep prompt and record the project folder before any write.

        Raises:
            ManualSweepError: When there is no session id, no vault CLI, or no project.
        """
        session_id = self._session_id()
        self._delete_abandoned_files()
        self.earlier_messages_path.unlink(missing_ok=True)
        transcript_path = transcript.find_transcript(session_id, env=self.env)
        entries = transcript.read_entries(transcript_path) if transcript_path else []
        job = SweepJob(
            window=[],
            cwd=str(self.cwd),
            session_id=session_id,
            session_url=transcript.session_url(entries),
            started=transcript.session_start(entries),
            base_commit=self.store.read_base_commit(),
            opening_folder=transcript.opening_folder(entries),
        )
        sweep = Sweep(self.store, self.config, vault=self.vault, env=self.env)
        earlier = newest_messages(transcript.messages_before_last_compaction(entries))
        composed = sweep.compose(
            job, manual=True, earlier_messages=self.earlier_messages_path if earlier else None
        )
        if isinstance(composed, str):
            raise ManualSweepError(composed)
        target, prompt = composed
        if earlier:
            self._write_earlier_messages(earlier)
        guard = WriteGuard(state_dir=self.store.state_dir, vault_root=self.vault_root)
        guard.capture_local(target)
        Started(
            session_id=session_id,
            target=target,
            before=snapshot.take(target.project_dir),
            local=guard.local_before,
        ).save(self.state_path)
        _log.info("manual sweep started")
        return prompt

    def finish(self) -> tuple[str, list[str]]:
        """Run the worker's backstops on what changed since `begin`; the counts and the notes.

        Removes the record once checked, so a second `finish` cannot pass for a sweep
        that never started.

        Raises:
            ManualSweepError: When this session has no manual sweep in progress.
        """
        session_id = self._session_id()
        started = Started.load(self.state_path)
        if started is None or started.session_id != session_id:
            msg = "no manual sweep in progress for this session: run sweep-prompt.py first"
            raise ManualSweepError(msg)
        target = started.target
        guard = WriteGuard(
            state_dir=self.store.state_dir,
            vault_root=self.vault_root,
            local_before=started.local,
        )
        changes = snapshot.diff(started.before, snapshot.take(target.project_dir))
        notes = guard.validate_writes([], target, changes)
        notes.extend(guard.enforce_shapes(changes, target))
        self.state_path.unlink(missing_ok=True)
        FailedSweeps(self.store.state_dir).clear(session_id)
        self.earlier_messages_path.unlink(missing_ok=True)
        suffix = f" (notes: {'; '.join(notes)})" if notes else ""
        _log.info("manual sweep checked: %s%s", changes.describe(), suffix)
        return changes.describe(), notes
