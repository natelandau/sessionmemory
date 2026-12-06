"""Tests for the guard that keeps the suite out of the developer's real vault."""

from __future__ import annotations

import pytest

from tests._vault_guard import VaultAccessGuard


@pytest.mark.parametrize(
    ("event", "relative_path"),
    [
        ("open", "projects/demo/learnings/page.md"),
        ("os.listdir", "projects"),
        ("os.scandir", ""),
        ("sqlite3.connect", "projects/demo/learnings/index.sqlite"),
    ],
)
def test_guard_refuses_paths_inside_the_root_only(tmp_path, event, relative_path):
    """Refuse an access inside the guarded root and allow one in a sibling directory."""
    root = tmp_path / "vault"
    root.mkdir()
    guard = VaultAccessGuard([str(root)])

    with pytest.raises(PermissionError, match="tests must not touch the real vault"):
        guard(event, (str(root / relative_path),))

    guard(event, (str(tmp_path / "vault-other" / relative_path),))
