"""Tests for the machine-local project roots file."""

from __future__ import annotations

from pathlib import Path

import pytest

from sessionmemory.lib import roots
from sessionmemory.lib.roots import RootsError


def test_load_is_empty_without_a_file(tmp_path):
    """Verify a machine with no roots file has no roots."""
    assert roots.load(tmp_path) == {}


def test_update_round_trips_and_keeps_other_slugs(tmp_path):
    """Verify an update adds its slugs without dropping the ones already recorded."""
    roots.update(tmp_path, {"invoice-api": "/repos/invoice-api"})
    roots.update(tmp_path, {"billing": "/repos/billing"})

    assert roots.load(tmp_path) == {
        "invoice-api": "/repos/invoice-api",
        "billing": "/repos/billing",
    }


def test_each_vault_has_its_own_table(tmp_path):
    """Verify two vaults on one machine never see each other's roots."""
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()

    roots.update(first, {"invoice-api": "/repos/invoice-api"})
    roots.update(second, {"invoice-api": "/scratch/invoice-api"})

    assert roots.load(first) == {"invoice-api": "/repos/invoice-api"}
    assert roots.load(second) == {"invoice-api": "/scratch/invoice-api"}


@pytest.mark.parametrize(
    "text",
    [
        "not = valid = toml\n",
        'vault = "not a table"\n',
        '["/vault"]\ninvoice-api = 3\n',
    ],
)
def test_load_reports_a_malformed_file(tmp_path, text):
    """Verify a malformed roots file is refused with an error naming the file."""
    path = roots.roots_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

    with pytest.raises(RootsError) as caught:
        roots.load(Path("/vault"))

    assert caught.value.path == path
    assert "roots.toml" in str(caught.value)


def test_roots_path_follows_xdg_state_home(monkeypatch):
    """Verify the file lives under the XDG state directory."""
    monkeypatch.setenv("XDG_STATE_HOME", "/state")

    assert roots.roots_path() == Path("/state/sessionmemory/roots.toml")


def test_update_leaves_the_file_alone_when_nothing_changes(tmp_path):
    """Verify recording roots the file already holds does not rewrite it."""
    roots.update(tmp_path, {"invoice-api": "/repos/invoice-api"})
    before = roots.roots_path().stat().st_ino

    roots.update(tmp_path, {"invoice-api": "/repos/invoice-api"})

    assert roots.roots_path().stat().st_ino == before


@pytest.mark.parametrize("content", [b"\xff\xfe not utf-8", None])
def test_load_reports_an_unreadable_file(tmp_path, content):
    """Verify a roots file that cannot be read or decoded is refused as itself."""
    path = roots.roots_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content or b"")
    if content is None:
        path.chmod(0)

    with pytest.raises(RootsError) as caught:
        roots.load(tmp_path)

    assert caught.value.path == path
