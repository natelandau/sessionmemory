"""Tests for the list of folders sessionmemory leaves alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sessionmemory.lib import config, exclusions

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture
def folders(tmp_path, monkeypatch) -> Path:
    """Build the folders the match table names, with `home` as the home folder."""
    for name in ("home/work", "repo/src", "worktree", "clients/a/b", "clients-old", "app/[id]"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "link").symlink_to(tmp_path / "repo")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path


@pytest.mark.parametrize(
    ("entry", "target", "repo_root", "matches"),
    [
        ("~", "home", None, True),
        ("~", "home/work", None, False),
        ("{tmp}/repo", "repo/src", "repo", True),
        ("{tmp}/repo", "worktree", "repo", True),
        ("{tmp}/clients/**", "clients", None, True),
        ("{tmp}/clients/**", "clients/a/b", None, True),
        ("{tmp}/clients/**", "clients-old", None, False),
        ("{tmp}/clients/**", "worktree", "clients/a", True),
        ("{tmp}/app/[id]", "app/[id]", None, True),
        ("{tmp}/link", "repo", "repo", True),
        ("{tmp}/missing", "repo", "repo", False),
    ],
)
def test_match(folders, write_exclude, entry, target, repo_root, matches):
    """Match an exact folder, a whole repository, or a tree, and nothing beside them."""
    typed = entry.replace("{tmp}", str(folders))
    write_exclude(typed)
    loaded = exclusions.load()
    assert loaded.problems == ()
    found = loaded.match(folders / target, folders / repo_root if repo_root else None)
    assert found == (typed if matches else None)


def test_match_covers_a_folder_deleted_since_the_session_ran(tmp_path, write_exclude):
    """Match an entry whose folder is gone, so a sweep that runs later still skips it."""
    gone = tmp_path / "worktree"
    write_exclude(str(gone))
    assert exclusions.load().match(target=gone, repo_root=None) == str(gone)


def test_match_ignores_letter_case_where_the_file_system_does(tmp_path, write_exclude):
    """Match an entry typed in another letter case when both name one folder."""
    folder = tmp_path / "Private"
    folder.mkdir()
    typed = tmp_path / "private"
    if not typed.exists():
        pytest.skip("this file system separates names by letter case")
    write_exclude(str(typed))
    assert exclusions.load().match(folder, None) == str(typed)


@pytest.mark.parametrize(
    "entry",
    ["relative/path", "", "/a/*/b", "/a/b?", "/a/**/b", "**", "~no-such-user/x", "/a\0b", 3],
)
def test_an_invalid_entry_is_a_problem_and_valid_ones_apply(tmp_path, write_exclude, entry):
    """Report an entry that cannot be used without losing the ones that can."""
    write_exclude(entry, str(tmp_path))
    loaded = exclusions.load()
    assert len(loaded.problems) == 1
    assert repr(entry) in loaded.problems[0]
    assert loaded.match(tmp_path, None) == str(tmp_path)


@pytest.mark.parametrize("text", ["not toml [", 'projects = "x"', '[projects]\nexclude = "/a"'])
def test_an_unusable_list_is_one_problem_naming_the_file(write_config, text):
    """Report a file or list that cannot be read rather than excluding nothing silently."""
    write_config(text)
    loaded = exclusions.load()
    assert loaded.entries == ()
    assert len(loaded.problems) == 1
    assert str(config.CONFIG_FILE) in loaded.problems[0]


@pytest.mark.parametrize("text", [None, "", "[projects]\n", '[vault]\nroot = "/v"\n'])
def test_no_list_means_no_exclusions_and_no_problems(write_config, text):
    """Treat a missing file or key as an empty list."""
    if text is not None:
        write_config(text)
    assert exclusions.load() == exclusions.Exclusions(entries=(), problems=())
