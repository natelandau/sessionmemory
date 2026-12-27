"""Tests for recording a directory as a project."""

from __future__ import annotations

from pathlib import Path

import pytest

from sessionmemory.lib import exclusions, registry, roots
from sessionmemory.lib.registration import (
    Candidate,
    RegistrationError,
    candidate,
    check_slug,
    connect_hint,
    derive_slug,
    record,
)


@pytest.mark.parametrize(
    ("remotes", "root", "expected"),
    [
        (("github.com/example/My.Repo",), "/work/elsewhere", "my-repo"),
        ((), "/work/Plain Dir", "plain-dir"),
        (("github.com/example/...",), "/work/fallback", "fallback"),
    ],
)
def test_derive_slug_prefers_the_remote_then_the_directory(remotes, root, expected):
    """Verify a slug comes from the first remote's name, then the directory name."""
    assert derive_slug(Candidate(root=Path(root), remotes=remotes)) == expected


def test_derive_slug_refuses_when_nothing_slugifies():
    """Verify a directory with no usable name asks for an explicit slug."""
    with pytest.raises(RegistrationError, match="cannot derive a slug"):
        derive_slug(Candidate(root=Path("/"), remotes=()))


@pytest.mark.parametrize(
    ("slug", "details"),
    [(" ", []), ("My-Repo", ["try: --slug my-repo"]), ("../x", ["try: --slug x"])],
)
def test_check_slug_refuses_anything_but_its_own_slug(slug, details):
    """Verify an explicit slug is refused rather than corrected, with the corrected form offered."""
    with pytest.raises(RegistrationError) as caught:
        check_slug(slug)
    assert caught.value.details == details


def test_candidate_refuses_a_missing_directory(tmp_path):
    """Verify a path that is not a directory is never registered."""
    with pytest.raises(RegistrationError, match="is not a directory"):
        candidate(tmp_path / "absent")


def test_candidate_refuses_an_excluded_folder(tmp_path, write_exclude):
    """Verify an excluded folder is refused with the entry that matched."""
    write_exclude(str(tmp_path))
    with pytest.raises(RegistrationError) as caught:
        candidate(tmp_path)
    assert caught.value.message == exclusions.excluded_message(tmp_path, str(tmp_path))


def test_candidate_refuses_every_folder_while_the_list_has_a_problem(tmp_path, write_exclude):
    """Verify a list that cannot be trusted stops registration and names its fault."""
    write_exclude("relative/path")
    with pytest.raises(RegistrationError) as caught:
        candidate(tmp_path)
    assert caught.value.details == list(exclusions.load().problems)


def test_record_files_the_project_and_creates_its_fields(vault, tmp_path):
    """Verify recording saves the entry and creates the field folders."""
    root = tmp_path / "plain"
    root.mkdir()

    registered = record(vault, candidate(root), None)

    assert registered.slug == "plain"
    assert registered.enclosing is None
    assert registry.load(vault)["plain"].root == str(root)
    assert (vault / "projects" / "plain" / "learnings").is_dir()


def test_record_refuses_a_directory_already_registered(vault, tmp_path):
    """Verify a second registration of the same root names the slug it already has."""
    root = tmp_path / "plain"
    root.mkdir()
    record(vault, candidate(root), None)

    with pytest.raises(RegistrationError, match="already registered as 'plain'"):
        record(vault, candidate(root), "other")


def test_record_reports_the_project_it_sits_inside(vault, tmp_path):
    """Verify a directory nested in a registered one names its enclosing project."""
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    record(vault, candidate(outer), None)

    registered = record(vault, candidate(inner), None)

    assert registered.enclosing is not None
    assert registered.enclosing.slug == "outer"


def _registered_elsewhere(vault, switch_machine, *, remotes=()) -> None:
    """Register `ops` on one machine, then switch to a second machine with no roots."""
    registry.save(vault, {"ops": registry.Project(slug="ops", remotes=remotes, root="/m1/ops")})
    switch_machine()


def test_record_connects_an_explicit_slug_with_no_root_here(vault, tmp_path, switch_machine):
    """Verify a folder joins a project registered on another machine under its slug."""
    _registered_elsewhere(vault, switch_machine)
    folder = tmp_path / "workspace"
    folder.mkdir()

    registered = record(vault, candidate(folder), "ops")

    assert registered.connected
    assert registered.slug == "ops"
    assert roots.load(vault) == {"ops": str(folder)}
    assert list(registry.load(vault)) == ["ops"]
    assert (vault / "projects" / "ops" / "learnings").is_dir()


@pytest.mark.parametrize(
    ("live_root_here", "found_remotes", "message"),
    [
        (True, (), "'ops' already has a root on this machine: "),
        (False, ("example.org/n/other",), "'ops' has other remotes: example.org/n/ops"),
    ],
)
def test_record_refuses_to_connect(
    vault, tmp_path, switch_machine, live_root_here, found_remotes, message
):
    """Verify connecting is refused when the project is already here or its remotes differ."""
    _registered_elsewhere(vault, switch_machine, remotes=("example.org/n/ops",))
    if live_root_here:
        here = tmp_path / "ops-here"
        here.mkdir()
        roots.update(vault, {"ops": str(here)})
    folder = tmp_path / "workspace"
    folder.mkdir()

    with pytest.raises(RegistrationError) as caught:
        record(vault, Candidate(root=folder, remotes=found_remotes), "ops")

    assert caught.value.message.startswith(message)


def test_record_names_the_connect_command_for_a_taken_derived_slug(vault, tmp_path, switch_machine):
    """Verify a derived slug taken by a project with no root here says how to connect."""
    _registered_elsewhere(vault, switch_machine)
    folder = tmp_path / "ops"
    folder.mkdir()

    with pytest.raises(RegistrationError) as caught:
        record(vault, candidate(folder), None)

    assert "is already in use" in caught.value.message
    assert caught.value.details == [connect_hint(registry.load(vault), "ops", candidate(folder))]


@pytest.mark.parametrize(
    ("slug", "root_here", "found_remotes", "expected"),
    [
        (
            "ops",
            False,
            (),
            (
                "if this folder is 'ops' on another machine, "
                "run: sessionmemory project register --slug ops --cwd '/work/my ops'"
            ),
        ),
        ("ops", True, (), None),
        ("ops", False, ("example.org/n/other",), None),
        ("unknown", False, (), None),
    ],
)
def test_connect_hint(tmp_path, slug, root_here, found_remotes, expected):
    """Verify the hint names a connect that would succeed, for the folder being registered."""
    root = str(tmp_path) if root_here else ""
    projects = {"ops": registry.Project(slug="ops", remotes=("example.org/n/ops",), root=root)}
    found = Candidate(root=Path("/work/my ops"), remotes=found_remotes)

    assert connect_hint(projects, slug, found) == expected
