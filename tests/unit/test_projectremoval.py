"""Tests for checking and carrying out the removal of a retired project."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from sessionmemory.lib import paths, projectremoval, registration, registry, roots
from sessionmemory.lib.projectremoval import (
    FileCounts,
    RemovalIncompleteError,
    RemovalRefusedError,
)

if TYPE_CHECKING:
    from pathlib import Path

SLUG = "invoice-api"
OTHER = "billing"


def _repo(root: Path) -> Path:
    root.mkdir(parents=True)
    for args in (("init", "-q", "."), ("commit", "-q", "--allow-empty", "-m", "init")):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    return root


def _register(vault: Path, root: Path, slug: str) -> Path:
    registration.record(vault, registration.candidate(root), slug)
    return root


@pytest.fixture
def checkout(vault, tmp_path) -> Path:
    """Register a git checkout as the project being removed."""
    return _register(vault, _repo(tmp_path / SLUG), SLUG)


@pytest.fixture
def outside(tmp_path) -> Path:
    """Return a directory outside every checkout, to run from."""
    path = tmp_path / "elsewhere"
    path.mkdir()
    return path


def _write(path: Path, text: str = "# page\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_prepare_counts_files_by_kind(vault, checkout, outside):
    """Verify the counts shown before removal split pages from the project's other files."""
    _write(paths.learnings_dir(vault, SLUG) / "first-learning.md")
    _write(paths.learnings_dir(vault, SLUG) / "second-learning.md")
    _write(paths.learnings_dir(vault, SLUG) / "nomic-embed-text-v1.5.sqlite3", "")
    _write(paths.logs_dir(vault, SLUG) / "2026-12-01-10-00.md")
    _write(paths.specs_dir(vault, SLUG) / "2026-12-01-retire.md")
    _write(paths.backlog_path(vault, SLUG))
    _write(paths.reference_dir(vault, SLUG) / "hosting.md")
    _write(paths.learnings_dir(vault, SLUG) / "Moved In By Hand.md")

    removal = projectremoval.prepare(vault, SLUG, outside)

    assert removal.counts == FileCounts(learnings=2, logs=1, specs=1, other=3)
    assert removal.folder == paths.project_dir(vault, SLUG)
    assert removal.folder_exists


@pytest.mark.parametrize("slug", ["old-service", "../other", f"{SLUG}/learnings"])
def test_prepare_refuses_an_unregistered_slug(vault, checkout, outside, slug):
    """Verify a slug outside the registry is refused, even one shaped like a path."""
    with pytest.raises(RemovalRefusedError) as caught:
        projectremoval.prepare(vault, slug, outside)

    assert slug in caught.value.message
    assert paths.project_dir(vault, SLUG).is_dir()


@pytest.mark.parametrize("where", ["root", "subdirectory", "symlink"])
def test_prepare_refuses_from_inside_the_root(vault, checkout, tmp_path, where):
    """Verify the command cannot remove the project it is run from, however it is reached."""
    sub = checkout / "src"
    sub.mkdir()
    cwd = {"root": checkout, "subdirectory": sub, "symlink": tmp_path / "shortcut"}[where]
    if where == "symlink":
        cwd.symlink_to(sub)

    with pytest.raises(RemovalRefusedError) as caught:
        projectremoval.prepare(vault, SLUG, cwd)

    assert str(checkout) in caught.value.message


def test_prepare_refuses_a_checkout_with_linked_entries(vault, checkout, outside):
    """Verify links into the vault folder block removal and are each named."""
    target = paths.local_dir(vault, SLUG) / paths.LOCAL_MD_FILE
    _write(target)
    (checkout / paths.LOCAL_MD_FILE).symlink_to(target)

    with pytest.raises(RemovalRefusedError) as caught:
        projectremoval.prepare(vault, SLUG, outside)

    assert paths.LOCAL_MD_FILE in caught.value.details


def test_prepare_allows_a_checkout_with_real_files(vault, checkout, outside):
    """Verify a real file at an entry's path is the checkout's own and blocks nothing."""
    _write(checkout / paths.LOCAL_MD_FILE)

    removal = projectremoval.prepare(vault, SLUG, outside)

    assert removal.root_exists
    assert removal.root == str(checkout)


def test_prepare_with_a_root_that_is_gone(vault, checkout, outside):
    """Verify a deleted checkout is no reason to refuse."""
    shutil.rmtree(checkout)

    removal = projectremoval.prepare(vault, SLUG, outside)

    assert removal.root == str(checkout)
    assert not removal.root_exists


def test_remove_deletes_entry_root_and_folder(vault, checkout, tmp_path, outside):
    """Verify removal clears all three records and leaves another project alone."""
    other_root = _register(vault, _repo(tmp_path / OTHER), OTHER)
    shutil.rmtree(checkout)

    projectremoval.remove(vault, projectremoval.prepare(vault, SLUG, outside))

    assert list(registry.load(vault)) == [OTHER]
    assert roots.load(vault) == {OTHER: str(other_root)}
    assert not paths.project_dir(vault, SLUG).exists()
    assert paths.project_dir(vault, OTHER).is_dir()


def test_remove_without_a_folder(vault, checkout, outside):
    """Verify a registered project with no vault folder is still removed from the registry."""
    shutil.rmtree(paths.project_dir(vault, SLUG))

    removal = projectremoval.prepare(vault, SLUG, outside)
    projectremoval.remove(vault, removal)

    assert not removal.folder_exists
    assert removal.counts == FileCounts(learnings=0, logs=0, specs=0, other=0)
    assert SLUG not in registry.load(vault)
    assert SLUG not in roots.load(vault)


def test_remove_refuses_a_slug_already_gone(vault, checkout, outside):
    """Verify a project removed meanwhile is refused and its folder kept."""
    removal = projectremoval.prepare(vault, SLUG, outside)
    with registry.locked(vault):
        projects = registry.load(vault)
        del projects[SLUG]
        registry.save(vault, projects)

    with pytest.raises(RemovalRefusedError):
        projectremoval.remove(vault, removal)

    assert paths.project_dir(vault, SLUG).is_dir()


def _worktree(checkout: Path, path: Path) -> Path:
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", path.name, str(path)],
        cwd=checkout,
        check=True,
        capture_output=True,
    )
    return path


def test_prepare_refuses_links_in_a_linked_worktree(vault, checkout, tmp_path, outside):
    """Verify a worktree's own links into the vault block removal as the main checkout's do."""
    target = paths.local_dir(vault, SLUG) / paths.LOCAL_MD_FILE
    _write(target)
    worktree = _worktree(checkout, tmp_path / "feature")
    (worktree / paths.LOCAL_MD_FILE).symlink_to(target)

    with pytest.raises(RemovalRefusedError) as caught:
        projectremoval.prepare(vault, SLUG, outside)

    assert str(worktree.resolve()) in caught.value.message


def test_prepare_refuses_from_inside_a_linked_worktree(vault, checkout, tmp_path):
    """Verify a worktree outside the root still counts as the project's checkout."""
    worktree = _worktree(checkout, tmp_path / "feature")

    with pytest.raises(RemovalRefusedError):
        projectremoval.prepare(vault, SLUG, worktree)


def test_prepare_refuses_from_inside_the_vault_folder(vault, checkout):
    """Verify the command cannot delete the folder it is run from."""
    with pytest.raises(RemovalRefusedError):
        projectremoval.prepare(vault, SLUG, paths.learnings_dir(vault, SLUG))


def test_prepare_refuses_a_folder_that_is_a_symlink(vault, checkout, tmp_path, outside):
    """Verify a linked project folder is refused, since it cannot be deleted as a tree."""
    folder = paths.project_dir(vault, SLUG)
    elsewhere = tmp_path / "moved"
    folder.rename(elsewhere)
    folder.symlink_to(elsewhere)

    with pytest.raises(RemovalRefusedError) as caught:
        projectremoval.prepare(vault, SLUG, outside)

    assert str(folder) in caught.value.message


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
@pytest.mark.parametrize("where", ["inside", "parent"])
def test_prepare_refuses_a_folder_it_cannot_delete(vault, checkout, outside, where):
    """Verify a read-only folder in or around the project is refused before anything changes."""
    locked = paths.plans_dir(vault, SLUG) / "sub"
    _write(locked / "a.md")
    if where == "parent":
        locked = paths.project_dir(vault, SLUG).parent
    locked.chmod(0o500)
    try:
        with pytest.raises(RemovalRefusedError) as caught:
            projectremoval.prepare(vault, SLUG, outside)
    finally:
        locked.chmod(0o755)

    assert str(locked) in caught.value.message
    assert SLUG in registry.load(vault)


def test_remove_reports_a_folder_it_failed_to_delete(vault, checkout, outside, monkeypatch):
    """Verify a delete that fails partway is reported with the folder, not raised raw."""
    removal = projectremoval.prepare(vault, SLUG, outside)

    def fail(path: Path) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(projectremoval.shutil, "rmtree", fail)

    with pytest.raises(RemovalIncompleteError) as caught:
        projectremoval.remove(vault, removal)

    assert str(removal.folder) in caught.value.message
    assert SLUG not in registry.load(vault)


def test_prepare_refuses_when_git_will_not_list_worktrees(vault, checkout, outside, monkeypatch):
    """Verify a git refusal is not mistaken for a folder outside git, which would skip worktrees."""
    refusal = subprocess.CompletedProcess(
        args=[], returncode=128, stdout="", stderr="fatal: detected dubious ownership in repository"
    )
    monkeypatch.setattr(projectremoval.localmd, "_git", lambda *_args, **_kwargs: refusal)

    with pytest.raises(RemovalRefusedError) as caught:
        projectremoval.prepare(vault, SLUG, outside)

    assert "dubious ownership" in caught.value.details[0]


def test_remove_still_deletes_the_folder_when_the_root_cannot_be_forgotten(
    vault, checkout, outside, monkeypatch
):
    """Verify a roots file that cannot be written still lets the folder go, and is reported."""
    removal = projectremoval.prepare(vault, SLUG, outside)

    def refuse(vault: Path, slug: str) -> None:
        msg = "roots.toml cannot be written"
        raise registry.RegistryError(msg, path=roots.roots_path())

    monkeypatch.setattr(projectremoval.registry, "forget_root", refuse)

    with pytest.raises(RemovalIncompleteError) as caught:
        projectremoval.remove(vault, removal)

    assert "roots.toml" in caught.value.message
    assert not removal.folder.exists()
    assert SLUG not in registry.load(vault)
