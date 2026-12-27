"""Build the Claude Code transcript entries the plugin tests share."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def user(text: str) -> dict:
    """Build a user entry with a plain-string content field."""
    return {"type": "user", "message": {"role": "user", "content": text}}


def compaction(summary: str = "This session is being continued.") -> list[dict]:
    """Build the two entries Claude Code writes for one compaction."""
    tools = "<system-reminder>\n<tools-used-before-summary>Bash</tools-used-before-summary>\n</system-reminder>"
    return [
        {"type": "system", "subtype": "compact_boundary"},
        {**user(f"{summary}\n\n{tools}"), "isCompactSummary": True},
    ]


def write_transcript(path: Path, entries: list[dict]) -> None:
    """Write entries as the JSONL file Claude Code keeps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
