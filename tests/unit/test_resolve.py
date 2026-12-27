"""Tests for mapping a working directory to a project slug."""

from __future__ import annotations

import subprocess

import pytest

from sessionmemory.lib import roots
from sessionmemory.lib.registry import Project, load, save
from sessionmemory.lib.resolve import resolve


def _run(*args: str, cwd) -> None:
    """Run a git command, failing the test on a non-zero exit."""
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _register(vault, root, remotes=("github.com/example/ledger-cli",)) -> None:
    """Write a one-project registry into the vault."""
    save(
        vault,
        {"ledger-cli": Project(slug="ledger-cli", remotes=tuple(remotes), root=str(root))},
    )


def test_unregistered_directory(tmp_path):
    """Report unregistered rather than guessing a slug."""
    vault = tmp_path / "vault"
    vault.mkdir()
    result = resolve(vault, tmp_path)
    assert not result.registered
    assert result.slug is None
    assert result.matched_by is None


def test_match_by_remote(tmp_path, monkeypatch):
    """Match on the normalized remote before anything else."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root="/somewhere/else")

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=tmp_path, remotes=("github.com/example/ledger-cli",)),
    )
    result = resolve(vault, tmp_path)
    assert result.slug == "ledger-cli"
    assert result.registered
    assert result.matched_by == "remote"


def test_match_by_repository_root_when_no_remote(tmp_path, monkeypatch):
    """Fall back to the repository root for a repository with no remote."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root=tmp_path, remotes=())

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=tmp_path, remotes=()),
    )
    result = resolve(vault, tmp_path)
    assert result.slug == "ledger-cli"
    assert result.matched_by == "root"


def test_worktree_resolves_to_the_parent_project(tmp_path, monkeypatch):
    """Resolve a worktree to its parent project, with is_worktree reported."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root=tmp_path)

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(
            repo_root=tmp_path,
            remotes=("github.com/example/ledger-cli",),
            worktree_root=tmp_path / "wt",
        ),
    )
    result = resolve(vault, tmp_path / "wt")
    assert result.slug == "ledger-cli"
    assert result.is_worktree


def test_subdirectory_of_a_registered_root_resolves(tmp_path, monkeypatch):
    """Resolve any directory beneath a registered root, not only the root itself."""
    vault = tmp_path / "vault"
    vault.mkdir()
    root = tmp_path / "notes"
    _register(vault, root=root, remotes=())

    monkeypatch.setattr("sessionmemory.lib.resolve.git_context", lambda _cwd: _FakeContext())
    result = resolve(vault, root / "a" / "b" / "c")
    assert result.slug == "ledger-cli"
    assert result.registered
    assert result.matched_by == "path"


def test_the_deepest_registered_root_wins(tmp_path, monkeypatch):
    """Resolve a nested project as itself rather than as the project containing it."""
    vault = tmp_path / "vault"
    vault.mkdir()
    outer = tmp_path / "outer"
    inner = outer / "nested" / "inner"
    save(
        vault,
        {
            "outer": Project(slug="outer", remotes=(), root=str(outer)),
            "inner": Project(slug="inner", remotes=(), root=str(inner)),
        },
    )

    monkeypatch.setattr("sessionmemory.lib.resolve.git_context", lambda _cwd: _FakeContext())
    assert resolve(vault, inner / "deep").slug == "inner"
    assert resolve(vault, outer / "nested").slug == "outer"


def test_a_repository_never_falls_through_to_a_containing_root(tmp_path, monkeypatch):
    """Report unregistered inside a git repository instead of walking up to an ancestor.

    The prefix walk is for directories outside git. Applying it inside a repository would
    hand a fresh checkout its parent directory's slug with nothing reported.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    outer = tmp_path / "outer"
    _register(vault, root=outer, remotes=())

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=outer / "repo", remotes=()),
    )
    result = resolve(vault, outer / "repo" / "src")
    assert not result.registered
    assert result.slug is None


def test_no_answer_from_git_does_not_fall_through_to_a_containing_root(tmp_path, monkeypatch):
    """Report unregistered when git could not answer, rather than walking up to an ancestor.

    Empty git facts mean "nothing is known" as often as they mean "no repository here", so
    the walk would absorb any repository git happened to refuse to inspect.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    outer = tmp_path / "outer"
    _register(vault, root=outer, remotes=())

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(git_answered=False),
    )
    result = resolve(vault, outer / "repo" / "src")
    assert not result.registered
    assert result.slug is None


def test_a_bare_repository_does_not_fall_through_to_a_containing_root(tmp_path, monkeypatch):
    """Report unregistered in a bare repository rather than absorbing it into its container.

    A repository is its own project boundary whether or not it has a working tree.
    """
    vault = tmp_path / "vault"
    vault.mkdir()
    outer = tmp_path / "outer"
    _register(vault, root=outer, remotes=())

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(is_bare=True),
    )
    result = resolve(vault, outer / "thing.git")
    assert not result.registered
    assert result.slug is None


def test_a_git_key_wins_over_a_containing_registered_root(tmp_path, monkeypatch):
    """Keep a registered repository resolving as itself when a registered root contains it."""
    vault = tmp_path / "vault"
    vault.mkdir()
    outer = tmp_path / "outer"
    repo = outer / "repo"
    save(
        vault,
        {
            "outer": Project(slug="outer", remotes=(), root=str(outer)),
            "repo": Project(slug="repo", remotes=("github.com/example/repo",), root=""),
        },
    )

    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=repo, remotes=("github.com/example/repo",)),
    )
    assert resolve(vault, repo).slug == "repo"


def test_end_to_end_with_a_real_repository_and_a_symlinked_registry_root(tmp_path):
    """Resolve through real git and a real registry entry, closing the seam between them.

    `git_context` canonicalizes the repository root; `find_by_root` must canonicalize
    the stored root too, or a registry entry written through a symlinked path (as
    `/tmp` and `/var` are on macOS) would silently fail to match and report the
    project as unregistered. Neither `git_context` nor `find_by_root` is faked here,
    so this exercises the real seam between them.
    """
    real_root = tmp_path / "real"
    real_root.mkdir()
    _run("init", "-q", ".", cwd=real_root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=real_root)

    link = tmp_path / "link"
    try:
        link.symlink_to(real_root)
    except OSError:
        pytest.skip("platform does not support symlinks")

    vault = tmp_path / "vault"
    vault.mkdir()
    # Register the uncanonicalized symlink path, not the real path git will report.
    _register(vault, root=link, remotes=())

    result = resolve(vault, link)
    assert result.slug == "ledger-cli"
    assert result.registered


def test_a_remote_match_records_a_missing_root(tmp_path, monkeypatch, switch_machine):
    """Record this machine's checkout the first time a project registered elsewhere is used."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root="/other-machine/ledger-cli")
    switch_machine()
    checkout = tmp_path / "ledger-cli"
    checkout.mkdir()
    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=checkout, remotes=("github.com/example/ledger-cli",)),
    )

    result = resolve(vault, checkout)

    assert result.project.root == str(checkout)
    assert roots.load(vault) == {"ledger-cli": str(checkout)}


@pytest.mark.parametrize(("stored_exists", "expected"), [(True, "stored"), (False, "checkout")])
def test_a_remote_match_replaces_only_a_dead_root(tmp_path, monkeypatch, stored_exists, expected):
    """Keep a root that still exists here, and replace one whose directory is gone."""
    vault = tmp_path / "vault"
    vault.mkdir()
    stored = tmp_path / "stored"
    if stored_exists:
        stored.mkdir()
    _register(vault, root=stored)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=checkout, remotes=("github.com/example/ledger-cli",)),
    )

    result = resolve(vault, checkout)

    want = str(stored if expected == "stored" else checkout)
    assert result.project.root == want
    assert roots.load(vault) == {"ledger-cli": want}


def test_a_worktree_records_its_main_checkout(tmp_path, monkeypatch, switch_machine):
    """Record the main checkout, never a linked worktree, as this machine's root."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root="/other-machine/ledger-cli")
    switch_machine()
    main = tmp_path / "ledger-cli"
    main.mkdir()
    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(
            repo_root=main,
            remotes=("github.com/example/ledger-cli",),
            worktree_root=tmp_path / "wt",
        ),
    )

    resolve(vault, tmp_path / "wt")

    assert roots.load(vault) == {"ledger-cli": str(main)}


def _fake_git(monkeypatch, repo_root, remotes) -> None:
    """Make `resolve` see a checkout at `repo_root` with `remotes`."""
    monkeypatch.setattr(
        "sessionmemory.lib.resolve.git_context",
        lambda _cwd: _FakeContext(repo_root=repo_root, remotes=remotes),
    )


def test_a_root_match_adds_the_checkout_remotes(tmp_path, monkeypatch):
    """Record a remote added to a checkout after its project was registered without one."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root=tmp_path, remotes=())
    _fake_git(monkeypatch, repo_root=tmp_path, remotes=("github.com/example/ledger-cli",))

    result = resolve(vault, tmp_path)

    assert result.slug == "ledger-cli"
    assert result.matched_by == "root"
    assert result.project.remotes == ("github.com/example/ledger-cli",)
    assert load(vault)["ledger-cli"].remotes == ("github.com/example/ledger-cli",)


def test_a_remote_match_adds_a_new_remote(tmp_path, monkeypatch):
    """Record a second remote beside the one the project was registered with."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root=tmp_path)
    _fake_git(
        monkeypatch,
        repo_root=tmp_path,
        remotes=("github.com/example/ledger-cli", "gitlab.com/example/ledger-cli"),
    )

    resolve(vault, tmp_path)

    assert load(vault)["ledger-cli"].remotes == (
        "github.com/example/ledger-cli",
        "gitlab.com/example/ledger-cli",
    )


def test_a_remote_another_project_owns_is_not_added(tmp_path, monkeypatch):
    """Leave a remote with the project that lists it, never giving it a second owner."""
    vault = tmp_path / "vault"
    vault.mkdir()
    save(
        vault,
        {
            "ledger-cli": Project(
                slug="ledger-cli", remotes=("github.com/example/ledger-cli",), root=str(tmp_path)
            ),
            "fork": Project(slug="fork", remotes=("github.com/up/fork",), root=""),
        },
    )
    # The checkout matches both projects by remote, so whichever one it resolves to, the
    # other remote belongs to the project it did not resolve to.
    _fake_git(
        monkeypatch,
        repo_root=tmp_path,
        remotes=("github.com/example/ledger-cli", "github.com/up/fork"),
    )

    resolve(vault, tmp_path)

    assert load(vault)["ledger-cli"].remotes == ("github.com/example/ledger-cli",)
    assert load(vault)["fork"].remotes == ("github.com/up/fork",)


def test_a_registry_write_failure_does_not_fail_resolve(tmp_path, monkeypatch):
    """Still answer which project a checkout is when its new remotes cannot be saved."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root=tmp_path, remotes=())
    _fake_git(monkeypatch, repo_root=tmp_path, remotes=("github.com/example/ledger-cli",))

    def read_only(**_kwargs: object) -> tuple[str, ...]:
        msg = "read-only file system"
        raise OSError(msg)

    monkeypatch.setattr("sessionmemory.lib.registry.add_remotes", read_only)

    result = resolve(vault, tmp_path)

    assert result.slug == "ledger-cli"
    assert "read-only file system" in result.remotes_not_saved


def test_an_excluded_checkout_writes_nothing(tmp_path, monkeypatch, switch_machine, write_exclude):
    """Name the project of an excluded checkout without recording its root or remotes."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root="/other-machine/ledger-cli")
    switch_machine()
    checkout = tmp_path / "ledger-cli"
    checkout.mkdir()
    listed = "github.com/example/ledger-cli"
    _fake_git(monkeypatch, checkout, (listed, "github.com/example/private-mirror"))
    write_exclude(str(checkout))

    result = resolve(vault, checkout)

    assert result.slug == "ledger-cli"
    assert result.excluded_by == str(checkout)
    assert load(vault)["ledger-cli"].remotes == (listed,)
    assert roots.load(vault) == {}


def test_a_faulty_exclude_list_holds_back_new_remotes(tmp_path, monkeypatch, write_exclude):
    """Add no remote while a faulty entry could be the one meant to cover the checkout."""
    vault = tmp_path / "vault"
    vault.mkdir()
    _register(vault, root=tmp_path)
    listed = "github.com/example/ledger-cli"
    _fake_git(monkeypatch, tmp_path, (listed, "github.com/example/private-mirror"))
    write_exclude("relative/path")

    assert resolve(vault, tmp_path).slug == "ledger-cli"
    assert load(vault)["ledger-cli"].remotes == (listed,)


class _FakeContext:
    """A stand-in for GitContext with controllable values."""

    def __init__(
        self,
        repo_root=None,
        remotes=(),
        worktree_root=None,
        *,
        git_answered=True,
        is_bare=False,
    ):
        self.repo_root = repo_root
        self.remotes = remotes
        self.worktree_root = worktree_root or repo_root
        self.git_answered = git_answered
        self.is_bare = is_bare

    @property
    def is_worktree(self) -> bool:
        """Report whether the working tree differs from the main checkout."""
        return self.repo_root != self.worktree_root
