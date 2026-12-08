"""Tests that the docs' pasted copies of agent-facing text match what the CLI prints."""

from __future__ import annotations

from pathlib import Path

import pytest

from sessionmemory.lib import agentguide, inject

REPO_ROOT = Path(__file__).parents[2]


@pytest.mark.parametrize(
    ("doc", "text"),
    [
        ("README.md", inject.GUIDANCE.format(command="sessionmemory")),
        ("docs/cli.md", inject.GUIDANCE.format(command="sessionmemory")),
        ("README.md", agentguide.PROMPT),
        ("docs/cli.md", agentguide.PROMPT),
    ],
    ids=["guidance-readme", "guidance-cli", "prompt-readme", "prompt-cli"],
)
def test_doc_copy_matches_the_printed_text(doc: str, text: str) -> None:
    """Fail when a doc's pasted copy of the guidance or prompt drifts from the code."""
    assert text in (REPO_ROOT / doc).read_text(encoding="utf-8")
