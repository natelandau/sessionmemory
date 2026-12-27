"""Tests for the session-context command."""

from __future__ import annotations

import json
import subprocess

import pytest
from typer.testing import CliRunner

from sessionmemory.cli import app

runner = CliRunner()


def _git(*args, cwd) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def workspace(vault, tmp_path, monkeypatch):
    """Build a vault plus a registered repository, and chdir into the repository."""
    repo = tmp_path / "demo"
    repo.mkdir()
    _git("init", "-q", ".", cwd=repo)
    _git("commit", "-q", "--allow-empty", "-m", "init", cwd=repo)
    _git("remote", "add", "origin", "git@example.org:example/demo.git", cwd=repo)
    assert runner.invoke(app, ["project", "register", "--cwd", str(repo)]).exit_code == 0
    monkeypatch.chdir(repo)
    return vault, repo


def test_session_context_lists_titles_and_exits_zero(workspace):
    """Verify session-context prints the guidance and every learning's title."""
    runner.invoke(app, ["new", "learning", "--title", "A learning", "--summary", "s"])

    result = runner.invoke(app, ["session-context", "--cli-name", "/x/sessionmemory"])

    assert result.exit_code == 0
    assert "## Using this vault" in result.stdout
    assert "  - A learning" in result.stdout
    assert "/x/sessionmemory search" in result.stdout


def test_session_context_json_names_the_same_fields_as_the_prose(workspace):
    """Verify --json carries the guidance, titles, and open work the prose renders."""
    runner.invoke(app, ["new", "learning", "--title", "A learning", "--summary", "s"])

    result = runner.invoke(app, ["session-context", "--cli-name", "/x/sessionmemory", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["project"] == "demo"
    assert payload["titles"] == ["A learning"]
    assert payload["open_backlog"] == 0
    assert payload["specs"] == 0
    assert payload["reference"] == []
    assert payload["runbooks"] == []
    assert payload["reviewed"] == ""
    assert payload["review_due"] is False
    assert "plans" not in payload
    assert "/x/sessionmemory search" in payload["guidance"]


def test_session_context_tolerates_a_page_with_invalid_utf8(workspace):
    """Verify session-context exits 0 rather than crashing on a page saved with invalid UTF-8."""
    vault, _ = workspace
    learnings = vault / "projects" / "demo" / "learnings"
    learnings.mkdir(parents=True, exist_ok=True)
    (learnings / "invalid.md").write_bytes(b"---\ntitle: t\nsummary: s\n---\n\xff\xfe\n")

    result = runner.invoke(app, ["session-context"])

    assert result.exit_code == 0, result.output


def test_session_context_unregistered_fails(vault, tmp_path):
    """Verify an unregistered directory is refused, not injected empty."""
    result = runner.invoke(app, ["session-context", "--cwd", str(tmp_path)])

    assert result.exit_code == 1


def test_session_context_names_the_cli_by_its_own_command_by_default(workspace):
    """Verify the guidance spells the CLI as `sessionmemory` when no --cli-name is given."""
    result = runner.invoke(app, ["session-context"])

    assert result.exit_code == 0
    assert "`sessionmemory search" in result.stdout
    assert "`vault search" not in result.stdout


def test_session_context_json_has_no_unadopted_local(workspace):
    """Verify --json no longer carries unadopted_local."""
    assert "unadopted_local" not in json.loads(
        runner.invoke(app, ["session-context", "--json"]).stdout
    )


def test_deprecated_inject_matches_session_context(workspace):
    """Verify the name and flag older plugins pass give the same block."""
    current = runner.invoke(app, ["session-context", "--cli-name", "/x/sessionmemory"])
    older = runner.invoke(app, ["inject", "--command", "/x/sessionmemory"])

    assert older.exit_code == 0
    assert older.stderr == ""
    assert "/x/sessionmemory search" in older.stdout
    assert older.stdout == current.stdout
