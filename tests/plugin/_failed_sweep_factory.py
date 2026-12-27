"""Build the failed-sweep record the plugin tests share."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from sessionhooks.failed_sweeps import FailedSweep  # ty: ignore[unresolved-import]

if TYPE_CHECKING:
    from pathlib import Path


def failed_sweep(session_id: str, *, cwd: Path) -> FailedSweep:
    """Build a retryable failure caused by a rejected API key, recorded just now."""
    now = time.time()
    return FailedSweep(
        session_id=session_id,
        transcript_path=str(cwd / f"{session_id}.jsonl"),
        cwd=str(cwd),
        reason="Invalid API key",
        changes="",
        failed_at=now,
        last_attempt=now,
        retry=True,
    )
