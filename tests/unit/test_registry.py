"""Tests for the project registry."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from sessionmemory.lib import registry, roots
from sessionmemory.lib.paths import SYSTEM_DIR
from sessionmemory.lib.registry import (
    REGISTRY_FILE,
    Project,
    RegistryError,
    find_by_path_prefix,
    find_by_remote,
    find_by_root,
    find_under_root,
    load,
    normalize_remote,
    save,
)


def _write_raw_registry(tmp_path, toml_text: str) -> None:
    """Write raw TOML straight to the registry path, bypassing `save`.

    Used to simulate a hand-edited `registry.toml` with a shape `save` would never
    produce, so `load`'s type validation can be exercised against it.
    """
    registry_dir = tmp_path / SYSTEM_DIR
    registry_dir.mkdir(parents=True, exist_ok=True)
    (registry_dir / REGISTRY_FILE).write_text(toml_text, encoding="utf-8")


@pytest.mark.parametrize(
    "url",
    [
        "ssh://git@gitea.example.org:2222/example/ledger-cli.git",
        "git@gitea.example.org:example/ledger-cli.git",
        "https://gitea.example.org/example/ledger-cli.git",
        "https://gitea.example.org/example/ledger-cli",
        "HTTPS://Gitea.Example.org/example/LEDGER-CLI.git",
    ],
)
def test_normalize_remote_collapses_equivalent_urls(url):
    """Reduce every spelling of one repository to the same key."""
    assert normalize_remote(url) == "gitea.example.org/example/ledger-cli"


def test_normalize_remote_keeps_distinct_repositories_distinct():
    """Do not collapse two different repositories onto one key."""
    a = normalize_remote("git@github.com:example/ledger-cli.git")
    b = normalize_remote("git@github.com:example/backup-tool.git")
    assert a != b


def test_save_then_load_round_trips(tmp_path):
    """Write the registry and read back an equal structure."""
    projects = {
        "ledger-cli": Project(
            slug="ledger-cli",
            remotes=("github.com/example/ledger-cli",),
            root="/Users/dev/repos/ledger-cli",
        )
    }
    save(tmp_path, projects)
    assert load(tmp_path) == projects


def test_save_keeps_roots_out_of_the_registry_file(tmp_path):
    """Verify roots go to the machine-local file, never to the shared registry."""
    save(
        tmp_path,
        {
            "ledger-cli": Project(
                slug="ledger-cli", remotes=("github.com/example/ledger-cli",), root="/r/ledger-cli"
            )
        },
    )

    text = (tmp_path / SYSTEM_DIR / REGISTRY_FILE).read_text(encoding="utf-8")
    assert "root" not in text
    assert roots.load(tmp_path) == {"ledger-cli": "/r/ledger-cli"}


def test_another_machine_sees_no_root(tmp_path, switch_machine):
    """Verify a project registered elsewhere has its remotes but no root here."""
    save(
        tmp_path,
        {
            "ledger-cli": Project(
                slug="ledger-cli", remotes=("github.com/example/ledger-cli",), root="/r/ledger-cli"
            )
        },
    )
    switch_machine()

    project = load(tmp_path)["ledger-cli"]

    assert project.root == ""
    assert project.remotes == ("github.com/example/ledger-cli",)


@pytest.mark.parametrize(
    ("legacy_exists", "recorded", "expected"),
    [
        (True, None, "legacy"),
        (False, None, ""),
        (True, "/elsewhere", "/elsewhere"),
    ],
)
def test_load_migrates_a_legacy_root(tmp_path, legacy_exists, recorded, expected):
    """Verify a root left in the registry moves to this machine only if it exists here."""
    legacy = tmp_path / "checkout"
    if legacy_exists:
        legacy.mkdir()
    if recorded is not None:
        roots.update(tmp_path, {"ledger-cli": recorded})
    _write_raw_registry(tmp_path, f'[projects.ledger-cli]\nremotes = []\nroot = "{legacy}"\n')

    want = str(legacy) if expected == "legacy" else expected
    assert load(tmp_path)["ledger-cli"].root == want
    assert roots.load(tmp_path).get("ledger-cli", "") == want


@pytest.mark.parametrize("registered", [True, False])
def test_load_reports_a_malformed_roots_file(tmp_path, registered):
    """Verify a broken roots file is reported as itself, with or without a registry."""
    if registered:
        save(tmp_path, {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="/r/ledger-cli")})
    roots.roots_path().parent.mkdir(parents=True, exist_ok=True)
    roots.roots_path().write_text("not = valid = toml\n", encoding="utf-8")

    with pytest.raises(RegistryError) as caught:
        load(tmp_path)

    assert caught.value.path == roots.roots_path()


@pytest.mark.parametrize(
    ("root", "expected"),
    [("", False), ("missing", False), ("here", True), ("relative", False)],
)
def test_root_exists(tmp_path, monkeypatch, root, expected):
    """Verify a usable root is an absolute path to a directory on this machine."""
    (tmp_path / "here").mkdir()
    monkeypatch.chdir(tmp_path)
    (tmp_path / "here-too").mkdir()
    value = {"": "", "relative": "here-too"}.get(root, str(tmp_path / root))

    assert Project(slug="ledger-cli", remotes=(), root=value).root_exists is expected


def test_load_missing_registry_returns_empty(tmp_path):
    """Treat an absent registry as empty rather than an error."""
    assert load(tmp_path) == {}


def test_save_creates_the_system_directory(tmp_path):
    """Create _system/ on first write."""
    save(tmp_path, {})
    assert (tmp_path / "_system" / "registry.toml").is_file()


def test_find_by_remote_matches_any_remote(tmp_path):
    """Match a project when any one of its remotes matches any candidate."""
    projects = {
        "ledger-cli": Project(
            slug="ledger-cli", remotes=("github.com/example/ledger-cli",), root="/r/ledger-cli"
        ),
    }
    assert find_by_remote(projects, ["github.com/example/ledger-cli"]).slug == "ledger-cli"
    assert find_by_remote(projects, ["github.com/example/other"]) is None


def test_find_by_root_matches_exactly(tmp_path):
    """Match a project by its recorded repository root."""
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="/r/ledger-cli")}
    assert find_by_root(projects, "/r/ledger-cli").slug == "ledger-cli"
    assert find_by_root(projects, "/r/ledger-cli/sub") is None


def test_find_by_root_matches_through_a_symlink(tmp_path):
    """Match a stored root against a resolved query even when either uses a symlink.

    A caller may store or query the same repository through different symlinked
    spellings (`/tmp` and `/var` are symlinks on macOS), so both sides must be
    canonicalized before comparison rather than compared as raw strings.
    """
    real_dir = tmp_path / "real"
    real_dir.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real_dir)
    except OSError:
        pytest.skip("platform does not support symlinks")

    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root=str(link))}
    assert find_by_root(projects, str(real_dir)).slug == "ledger-cli"


def test_find_by_root_ignores_empty_query():
    """Never treat an empty query as a match for an empty stored root.

    `Path("").resolve()` returns the current working directory, so without this
    guard an empty query would match whatever directory the process happens to be
    running in.
    """
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="")}
    assert find_by_root(projects, "") is None


def test_find_by_root_skips_a_relative_root(tmp_path, monkeypatch):
    """Never measure a hand-edited relative root from wherever the process is running."""
    monkeypatch.chdir(tmp_path)
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="relative/ledger-cli")}
    assert find_by_root(projects, str(tmp_path / "relative" / "ledger-cli")) is None


def test_find_by_root_handles_a_root_that_no_longer_exists_on_disk(tmp_path):
    """Do not raise when a stored root has since been deleted."""
    projects = {
        "ledger-cli": Project(slug="ledger-cli", remotes=(), root=str(tmp_path / "gone")),
    }
    assert find_by_root(projects, str(tmp_path / "gone")).slug == "ledger-cli"
    assert find_by_root(projects, str(tmp_path / "elsewhere")) is None


def test_find_by_path_prefix_matches_a_root_and_its_descendants():
    """Match the root itself and any directory beneath it."""
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="/r/ledger-cli")}
    assert find_by_path_prefix(projects, "/r/ledger-cli").slug == "ledger-cli"
    assert find_by_path_prefix(projects, "/r/ledger-cli/a/b/c").slug == "ledger-cli"
    assert find_by_path_prefix(projects, "/r/other") is None
    assert find_by_path_prefix(projects, "/r/ledger-cli-adjacent") is None


def test_find_under_root_lists_other_absolute_roots_beneath_it():
    """Name the roots strictly inside a root, skipping itself, neighbors, and relative roots."""
    projects = {
        "outer": Project(slug="outer", remotes=(), root="/r/outer"),
        "inner": Project(slug="inner", remotes=(), root="/r/outer/a"),
        "twin": Project(slug="twin", remotes=(), root="/r/outer"),
        "adjacent": Project(slug="adjacent", remotes=(), root="/r/outer-x"),
        "loose": Project(slug="loose", remotes=(), root="outer/b"),
        "empty": Project(slug="empty", remotes=(), root=""),
    }

    assert find_under_root(projects, "/r/outer", exclude="outer") == (Path("/r/outer/a"),)


def test_find_by_path_prefix_prefers_the_deepest_root():
    """Resolve a nested project as itself rather than as the one containing it."""
    projects = {
        "outer": Project(slug="outer", remotes=(), root="/r/outer"),
        "inner": Project(slug="inner", remotes=(), root="/r/outer/nested/inner"),
    }
    assert find_by_path_prefix(projects, "/r/outer/nested/inner/deep").slug == "inner"
    assert find_by_path_prefix(projects, "/r/outer/nested").slug == "outer"


def test_find_by_path_prefix_matches_through_a_symlink(tmp_path):
    """Canonicalize both sides, so a symlinked spelling of either still matches."""
    real_dir = tmp_path / "real"
    (real_dir / "sub").mkdir(parents=True)
    link = tmp_path / "link"
    try:
        link.symlink_to(real_dir)
    except OSError:
        pytest.skip("platform does not support symlinks")

    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root=str(link))}
    assert find_by_path_prefix(projects, str(real_dir / "sub")).slug == "ledger-cli"


def test_find_by_path_prefix_ignores_empty_values():
    """Never let an empty query or an empty stored root produce a match."""
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="")}
    assert find_by_path_prefix(projects, "") is None
    assert find_by_path_prefix(projects, "/r/ledger-cli") is None


def test_find_by_path_prefix_skips_a_relative_root(tmp_path, monkeypatch):
    """Never measure a hand-edited relative root from wherever the process is running."""
    monkeypatch.chdir(tmp_path)
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="relative/ledger-cli")}
    assert find_by_path_prefix(projects, str(tmp_path / "relative" / "ledger-cli" / "sub")) is None


def test_find_by_path_prefix_breaks_a_tie_on_slug_order():
    """Answer the same way every run when two entries record the same root."""
    projects = {
        "second": Project(slug="second", remotes=(), root="/r/shared"),
        "first": Project(slug="first", remotes=(), root="/r/shared"),
    }
    assert find_by_path_prefix(projects, "/r/shared/sub").slug == "first"


def test_load_rejects_non_table_top_level_projects(tmp_path):
    """Reject `projects` written as a scalar instead of a table."""
    _write_raw_registry(tmp_path, 'projects = "oops"\n')
    with pytest.raises(RegistryError, match="projects"):
        load(tmp_path)


def test_load_rejects_non_table_entry(tmp_path):
    """Reject an entry written as a scalar instead of a table."""
    _write_raw_registry(tmp_path, "[projects]\nledger-cli = 1\n")
    with pytest.raises(RegistryError, match="ledger-cli"):
        load(tmp_path)


def test_load_rejects_remotes_that_are_not_a_list(tmp_path):
    """Reject a `remotes` field written as a bare string instead of a list."""
    _write_raw_registry(
        tmp_path,
        '[projects.ledger-cli]\nremotes = "github.com/example/ledger-cli"\nroot = "/r/ledger-cli"\n',
    )
    with pytest.raises(RegistryError, match="remotes"):
        load(tmp_path)


def test_load_rejects_root_that_is_not_a_string(tmp_path):
    """Reject a `root` field written as a number instead of a string."""
    _write_raw_registry(tmp_path, "[projects.ledger-cli]\nroot = 1\n")
    with pytest.raises(RegistryError, match="root"):
        load(tmp_path)


def test_load_rejects_syntactically_invalid_toml(tmp_path):
    """Reject a hand-edited registry that is not valid TOML at all.

    A syntax error and a structural error are both a broken hand-edited file from
    the caller's point of view, so both raise the same `RegistryError`.
    """
    _write_raw_registry(tmp_path, "this is not [ valid toml")
    with pytest.raises(RegistryError, match="not valid TOML"):
        load(tmp_path)


def test_load_refuses_a_slug_that_is_not_slug_shaped(tmp_path):
    """Reject a registry key that would walk a project's files outside the vault."""
    _write_raw_registry(
        tmp_path,
        '[projects."../../escaped"]\nremotes = []\nroot = "/r"\n',
    )
    with pytest.raises(RegistryError, match="not a valid project slug"):
        load(tmp_path)


def test_load_refuses_a_slug_that_cannot_be_slugified(tmp_path):
    """Reject a registry key that slugifies to nothing, not just one that slugifies differently.

    `ids.slugify` raises ValueError for a title with no usable characters, a
    different failure mode from the key that merely maps to a different slug
    (covered above); both must be refused the same way.
    """
    # Given a registry key with no characters that survive slugification
    _write_raw_registry(
        tmp_path,
        '[projects."!!!"]\nremotes = []\nroot = "/r"\n',
    )

    # When loading the registry / Then it is refused the same way a mismatched slug is
    with pytest.raises(RegistryError, match="not a valid project slug"):
        load(tmp_path)


def test_load_ignores_a_legacy_tags_key(tmp_path):
    """Verify a registry written by the old CLI still loads."""
    (tmp_path / "_system").mkdir()
    (tmp_path / "_system" / "registry.toml").write_text(
        '[projects.demo]\nremotes = ["example.org/n/demo"]\nroot = "/r"\ntags = ["pytest"]\n',
        encoding="utf-8",
    )

    assert registry.load(tmp_path)["demo"].remotes == ("example.org/n/demo",)


def test_save_then_load_round_trips_the_review_date(tmp_path):
    """Verify the review date survives a save and load and is written as a string."""
    save(
        tmp_path,
        {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="/r", reviewed="2026-10-13")},
    )

    assert load(tmp_path)["ledger-cli"].reviewed == "2026-10-13"
    text = (tmp_path / SYSTEM_DIR / REGISTRY_FILE).read_text(encoding="utf-8")
    assert 'reviewed = "2026-10-13"' in text


def test_save_omits_an_empty_review_date(tmp_path):
    """Verify a project never reviewed leaves no key in the file."""
    save(tmp_path, {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="/r")})

    text = (tmp_path / SYSTEM_DIR / REGISTRY_FILE).read_text(encoding="utf-8")
    assert "reviewed" not in text
    assert load(tmp_path)["ledger-cli"].reviewed == ""


def test_load_reads_a_bare_toml_date_as_an_iso_string(tmp_path):
    """Verify an unquoted TOML date is read as its `YYYY-MM-DD` string."""
    _write_raw_registry(tmp_path, "[projects.ledger-cli]\nreviewed = 2026-08-01\n")
    assert load(tmp_path)["ledger-cli"].reviewed == "2026-08-01"


def test_load_reads_a_bare_toml_datetime_as_its_date(tmp_path):
    """Verify an unquoted TOML datetime keeps only its date."""
    _write_raw_registry(tmp_path, "[projects.ledger-cli]\nreviewed = 2026-08-01T09:30:00\n")
    assert load(tmp_path)["ledger-cli"].reviewed == "2026-08-01"


@pytest.mark.parametrize("value", ["5", "true", "09:30:00", '["2026-08-01"]'])
def test_load_treats_any_other_review_value_as_never_reviewed(tmp_path, value):
    """Verify a review value that is neither a string nor a date reads as never reviewed."""
    _write_raw_registry(tmp_path, f"[projects.ledger-cli]\nreviewed = {value}\n")
    assert load(tmp_path)["ledger-cli"].reviewed == ""


def test_mark_reviewed_sets_only_that_project(tmp_path):
    """Verify marking one project leaves the others unreviewed."""
    save(
        tmp_path,
        {
            "a": Project(slug="a", remotes=(), root="/a"),
            "b": Project(slug="b", remotes=(), root="/b"),
        },
    )

    registry.mark_reviewed(tmp_path, "a", "2026-10-13")

    loaded = load(tmp_path)
    assert loaded["a"].reviewed == "2026-10-13"
    assert loaded["b"].reviewed == ""


def test_mark_reviewed_rejects_an_unregistered_slug(tmp_path):
    """Verify an unknown slug raises rather than creating an entry."""
    with pytest.raises(RegistryError, match="nope"):
        registry.mark_reviewed(tmp_path, "nope", "2026-10-13")


def _try_lock(directory: Path) -> bool:
    """Report whether a second, non-blocking exclusive flock on `directory` succeeds."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def test_locked_holds_an_exclusive_lock_on_the_system_directory(tmp_path):
    """Verify a second lock on `_system/` is refused inside the context and granted after."""
    # Given a vault with its system directory
    system = tmp_path / SYSTEM_DIR
    system.mkdir()
    before = sorted(system.iterdir())
    # When inside the context / Then another writer cannot take the lock
    with registry.locked(tmp_path):
        assert _try_lock(system) is False
    # Then the lock is released and no lock file was left behind
    assert _try_lock(system) is True
    assert sorted(system.iterdir()) == before


def test_mark_reviewed_saves_under_the_lock(tmp_path, monkeypatch):
    """Verify mark_reviewed writes the registry only while it holds the lock."""
    # Given a registered project and a save that records whether the lock was held
    registry.save(tmp_path, {"a": Project(slug="a", remotes=(), root="/a")})
    held: list[bool] = []
    real_save = registry.save

    def _probing_save(vault, projects) -> None:
        held.append(not _try_lock(vault / SYSTEM_DIR))
        real_save(vault, projects)

    monkeypatch.setattr(registry, "save", _probing_save)
    # When marking it reviewed
    registry.mark_reviewed(tmp_path, "a", "2026-10-13")
    # Then the save ran under the lock
    assert held == [True]
    assert registry.load(tmp_path)["a"].reviewed == "2026-10-13"


def test_two_locked_writers_in_sequence_keep_both_entries(tmp_path):
    """Verify each load-modify-save under the lock sees the entry the one before it wrote."""
    # When two writers each add their own project under the lock
    for slug in ("a", "b"):
        with registry.locked(tmp_path):
            projects = registry.load(tmp_path)
            projects[slug] = Project(slug=slug, remotes=(), root=f"/{slug}")
            registry.save(tmp_path, projects)
    # Then both entries survive
    assert sorted(registry.load(tmp_path)) == ["a", "b"]


_TWO_PROJECTS = {
    "ledger-cli": Project(slug="ledger-cli", remotes=("github.com/example/ledger-cli",), root=""),
    "fork": Project(slug="fork", remotes=("github.com/up/fork",), root=""),
}


@pytest.mark.parametrize(
    ("remotes", "addable", "owned_elsewhere", "unconfirmed"),
    [
        (("github.com/example/ledger-cli",), (), (), ()),
        (
            ("github.com/example/ledger-cli", "gitlab.com/example/ledger-cli"),
            ("gitlab.com/example/ledger-cli",),
            (),
            (),
        ),
        (
            ("github.com/example/ledger-cli", "github.com/up/fork"),
            (),
            (registry.OwnedRemote(remote="github.com/up/fork", owner="fork"),),
            (),
        ),
        (
            ("gitlab.com/example/ledger-cli", "github.com/up/fork"),
            (),
            (registry.OwnedRemote(remote="github.com/up/fork", owner="fork"),),
            ("gitlab.com/example/ledger-cli",),
        ),
        (("gitlab.com/example/ledger-cli",), (), (), ("gitlab.com/example/ledger-cli",)),
        ((), (), (), ()),
    ],
)
def test_unlisted_remotes_sorts_each_remote_the_entry_lacks(
    remotes, addable, owned_elsewhere, unconfirmed
):
    """Offer a remote only to a project the checkout shares a remote with, and no other owns."""
    found = registry.unlisted_remotes(projects=_TWO_PROJECTS, slug="ledger-cli", remotes=remotes)

    assert found.addable == addable
    assert found.owned_elsewhere == owned_elsewhere
    assert found.unconfirmed == unconfirmed


def test_unlisted_remotes_offers_every_remote_to_an_entry_with_none():
    """Add a first remote to a project registered before it had one."""
    projects = {"ledger-cli": Project(slug="ledger-cli", remotes=(), root="")}

    found = registry.unlisted_remotes(
        projects=projects, slug="ledger-cli", remotes=["github.com/example/ledger-cli"]
    )

    assert found.addable == ("github.com/example/ledger-cli",)
    assert found.unconfirmed == ()


def test_add_remotes_appends_and_saves(tmp_path):
    """Store a remote the project gained after registration, after the ones it had."""
    save(
        tmp_path,
        {
            "ledger-cli": Project(
                slug="ledger-cli", remotes=("gitea.lan/example/ledger-cli",), root=""
            )
        },
    )

    added = registry.add_remotes(
        vault=tmp_path,
        slug="ledger-cli",
        remotes=["gitea.lan/example/ledger-cli", "github.com/example/ledger-cli"],
    )

    assert added == ("github.com/example/ledger-cli",)
    assert load(tmp_path)["ledger-cli"].remotes == (
        "gitea.lan/example/ledger-cli",
        "github.com/example/ledger-cli",
    )


def test_add_remotes_does_not_write_when_nothing_is_missing(tmp_path, monkeypatch):
    """Leave the shared registry untouched when the project already lists every remote."""
    save(tmp_path, _TWO_PROJECTS)

    def refuse(*_args: object) -> None:
        raise AssertionError

    monkeypatch.setattr(registry, "save", refuse)

    assert (
        registry.add_remotes(
            vault=tmp_path, slug="ledger-cli", remotes=["github.com/example/ledger-cli"]
        )
        == ()
    )


def test_add_remotes_rejects_an_unregistered_slug(tmp_path):
    """Refuse to add remotes to a project the registry does not hold."""
    save(tmp_path, _TWO_PROJECTS)

    with pytest.raises(RegistryError, match="'nope' is not registered"):
        registry.add_remotes(vault=tmp_path, slug="nope", remotes=["github.com/example/nope"])
