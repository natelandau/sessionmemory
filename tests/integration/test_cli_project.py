"""Tests for the project command."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from sessionmemory.cli import app
from sessionmemory.commands import _common
from sessionmemory.lib import paths as paths_lib
from sessionmemory.lib import registry, roots
from sessionmemory.lib.config import today

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()
REMOTE = "ssh://git@gitea.example.org:2222/example/demo.git"


def _run(*args: str, cwd) -> None:
    """Run a git command, failing the test on a non-zero exit."""
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    """Build a git repository with a remote."""
    root = tmp_path / "demo"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=root)
    _run("remote", "add", "origin", REMOTE, cwd=root)
    return root


def test_project_register_then_view(vault, repo):
    """Register a project, then resolve it by remote."""
    registered = runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    assert registered.exit_code == 0

    result = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["slug"] == "demo"
    assert payload["registered"] is True
    assert payload["is_worktree"] is False
    assert payload["paths"] == paths_lib.project_paths(vault, "demo")


def test_project_is_idempotent(vault, repo):
    """Refuse a second registration rather than creating a duplicate."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    second = runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    assert second.exit_code != 0
    # pp.error writes to stderr; .output is the combined stream a user would see.
    assert "already registered" in second.output


def test_project_accepts_an_explicit_slug(vault, repo):
    """Let the caller override the slug derived from the remote."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo), "--slug", "custom"])
    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(repo), "--json"]).stdout)
    assert payload["slug"] == "custom"


def test_worktree_resolves_to_the_parent_project(vault, repo, tmp_path):
    """Resolve a worktree to the project its main checkout registered."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    worktree = tmp_path / "feature"
    _run("worktree", "add", "-q", str(worktree), "-b", "feature", cwd=repo)

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(worktree), "--json"]).stdout)
    assert payload["slug"] == "demo"
    assert payload["is_worktree"] is True


def test_project_prose_reports_registered_project(vault, repo):
    """Print a human-readable summary when --json is not requested."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    result = runner.invoke(app, ["project", "--cwd", str(repo)])
    assert result.exit_code == 0
    assert "demo" in result.output


def test_project_prose_reports_unregistered_directory(vault, repo):
    """Print a human-readable message when the directory is not registered."""
    result = runner.invoke(app, ["project", "--cwd", str(repo)])
    assert result.exit_code != 0
    assert "not a registered project" in result.output


def test_project_refuses_a_slug_already_in_use(vault, repo, tmp_path):
    """Refuse a colliding slug from an unrelated repository rather than overwrite it."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    other = tmp_path / "other"
    other.mkdir()
    _run("init", "-q", ".", cwd=other)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=other)

    result = runner.invoke(app, ["project", "register", "--cwd", str(other), "--slug", "demo"])
    assert result.exit_code != 0
    assert "'demo' already has a root on this machine" in result.output


def test_project_falls_back_to_directory_name_without_a_remote(vault, tmp_path):
    """Derive the slug from the directory when there is no remote to read."""
    root = tmp_path / "no-remote-repo"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=root)

    result = runner.invoke(app, ["project", "register", "--cwd", str(root)])
    assert result.exit_code == 0

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(root), "--json"]).stdout)
    assert payload["slug"] == "no-remote-repo"


def test_project_skips_a_remote_that_normalizes_to_no_name(vault, tmp_path):
    """Verify a remote that yields no name is skipped in favor of the next one that does."""
    # Given a repo whose first remote normalizes to "" (a bare "/" rsplits to no name)
    # and whose second remote yields a real one
    root = tmp_path / "demo"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=root)
    _run("remote", "add", "origin", "/", cwd=root)
    _run("remote", "add", "upstream", "https://example.org/team/other-repo.git", cwd=root)

    # When registering the project
    result = runner.invoke(app, ["project", "register", "--cwd", str(root)])

    # Then registration succeeds and the slug is derived from the remote that yields a name
    assert result.exit_code == 0
    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(root), "--json"]).stdout)
    assert payload["slug"] == "other-repo"


def test_project_register_and_view_a_directory_outside_git(vault, tmp_path):
    """Register a directory git does not know, keyed on the directory itself."""
    plain = tmp_path / "notes-dir"
    plain.mkdir()

    registered = runner.invoke(app, ["project", "register", "--cwd", str(plain)])
    assert registered.exit_code == 0

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(plain), "--json"]).stdout)
    assert payload["slug"] == "notes-dir"
    assert payload["registered"] is True
    assert payload["repo_root"] is None


def test_project_from_a_subdirectory_of_a_directory_outside_git(vault, tmp_path):
    """Resolve from several levels down, since only the root is registered."""
    plain = tmp_path / "notes-dir"
    deep = plain / "a" / "b" / "c"
    deep.mkdir(parents=True)
    runner.invoke(app, ["project", "register", "--cwd", str(plain)])

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(deep), "--json"]).stdout)
    assert payload["slug"] == "notes-dir"


def test_project_refuses_a_second_registration_of_the_same_directory(vault, tmp_path):
    """Refuse a directory outside git that is already registered."""
    plain = tmp_path / "notes-dir"
    plain.mkdir()
    runner.invoke(app, ["project", "register", "--cwd", str(plain)])

    second = runner.invoke(app, ["project", "register", "--cwd", str(plain)])
    assert second.exit_code != 0
    assert "already registered" in second.output


def test_the_deepest_registered_directory_wins(vault, tmp_path):
    """Resolve to the innermost registered project when two contain the directory."""
    outer = tmp_path / "outer"
    inner = outer / "nested" / "inner"
    inner.mkdir(parents=True)
    runner.invoke(app, ["project", "register", "--cwd", str(outer)])
    runner.invoke(app, ["project", "register", "--cwd", str(inner)])

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(inner), "--json"]).stdout)
    assert payload["slug"] == "inner"

    outer_payload = json.loads(
        runner.invoke(app, ["project", "--cwd", str(outer / "nested"), "--json"]).stdout
    )
    assert outer_payload["slug"] == "outer"


def test_a_repository_inside_a_registered_directory_resolves_as_itself(vault, tmp_path):
    """Keep git keys ahead of the prefix walk, so a nested repository keeps its own slug."""
    outer = tmp_path / "outer"
    nested = outer / "nested-repo"
    nested.mkdir(parents=True)
    _run("init", "-q", ".", cwd=nested)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=nested)
    _run("remote", "add", "origin", "ssh://git@gitea.example.org/example/nested.git", cwd=nested)

    runner.invoke(app, ["project", "register", "--cwd", str(outer)])
    runner.invoke(app, ["project", "register", "--cwd", str(nested)])

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(nested), "--json"]).stdout)
    assert payload["slug"] == "nested"


def test_an_unregistered_repository_is_never_absorbed_by_a_registered_ancestor(vault, tmp_path):
    """Report a fresh repository as unregistered, whatever registered directory contains it.

    A repository is its own project boundary. Absorbing it would file its notes under the
    parent directory's slug with nothing reported, and a slug is permanent once notes
    carry it.
    """
    outer = tmp_path / "outer"
    nested = outer / "nested-repo"
    nested.mkdir(parents=True)
    _run("init", "-q", ".", cwd=nested)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=nested)

    runner.invoke(app, ["project", "register", "--cwd", str(outer)])

    resolved = runner.invoke(app, ["project", "--cwd", str(nested), "--json"])
    assert resolved.exit_code != 0
    assert json.loads(resolved.stdout)["registered"] is False


def test_a_subdirectory_of_a_repository_is_never_absorbed_either(vault, tmp_path):
    """Keep the boundary at the repository, not at the directory the caller happens to be in."""
    outer = tmp_path / "outer"
    nested = outer / "nested-repo"
    deep = nested / "src" / "pkg"
    deep.mkdir(parents=True)
    _run("init", "-q", ".", cwd=nested)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=nested)

    runner.invoke(app, ["project", "register", "--cwd", str(outer)])

    resolved = runner.invoke(app, ["project", "--cwd", str(deep), "--json"])
    assert resolved.exit_code != 0
    assert json.loads(resolved.stdout)["registered"] is False


def test_project_refuses_a_bare_repository(vault, tmp_path):
    """Refuse a bare repository rather than register the directory that contains it."""
    container = tmp_path / "bareparent"
    container.mkdir()
    bare = container / "thing.git"
    _run("init", "--bare", "-q", str(bare), cwd=container)

    result = runner.invoke(app, ["project", "register", "--cwd", str(bare)])
    assert result.exit_code != 0
    assert "bare repository" in result.output
    assert not (vault / "_system" / "registry.toml").exists()


def test_a_bare_repository_inside_a_registered_directory_reports_unregistered(vault, tmp_path):
    """Keep a bare repository outside the project its container registered."""
    outer = tmp_path / "outer"
    outer.mkdir()
    bare = outer / "bare.git"
    _run("init", "--bare", "-q", str(bare), cwd=outer)

    runner.invoke(app, ["project", "register", "--cwd", str(outer)])

    resolved = runner.invoke(app, ["project", "--cwd", str(bare), "--json"])
    assert resolved.exit_code != 0
    assert json.loads(resolved.stdout)["registered"] is False


def test_project_refuses_a_path_that_does_not_exist(vault, tmp_path):
    """Refuse a mistyped --cwd instead of registering a directory nobody has."""
    result = runner.invoke(
        app, ["project", "register", "--cwd", str(tmp_path / "does-not-exist-typo")]
    )
    assert result.exit_code != 0
    assert "not a directory" in result.output
    assert not (vault / "_system" / "registry.toml").exists()


def test_project_refuses_a_file(vault, tmp_path):
    """Refuse a file, which would otherwise root a project at something with no contents."""
    note = tmp_path / "afile.md"
    note.write_text("x", encoding="utf-8")

    result = runner.invoke(app, ["project", "register", "--cwd", str(note)])
    assert result.exit_code != 0
    assert "not a directory" in result.output
    assert not (vault / "_system" / "registry.toml").exists()


def _hide_git(tmp_path, monkeypatch) -> None:
    """Empty PATH of every git, so every git call fails the way a missing binary does."""
    empty = tmp_path / "empty-bin"
    empty.mkdir(exist_ok=True)
    monkeypatch.setenv("PATH", str(empty))


def test_an_unregistered_repository_is_not_absorbed_when_git_cannot_answer(
    vault, tmp_path, monkeypatch
):
    """Keep the repository boundary when git cannot be asked where the boundary is.

    Empty git facts are not evidence of a plain directory, so treating them as such would
    hand the enclosing project's slug to any repository git failed to inspect.
    """
    outer = tmp_path / "outer"
    nested = outer / "nested-repo"
    nested.mkdir(parents=True)
    _run("init", "-q", ".", cwd=nested)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=nested)
    runner.invoke(app, ["project", "register", "--cwd", str(outer)])

    _hide_git(tmp_path, monkeypatch)

    resolved = runner.invoke(app, ["project", "--cwd", str(nested), "--json"])
    payload = json.loads(resolved.stdout)
    assert resolved.exit_code != 0
    assert payload["registered"] is False
    # A null root for a real repository is what proves git was unreachable here, so the
    # assertion above is about the gate rather than about git finding nothing.
    assert payload["repo_root"] is None


def test_project_refuses_when_git_cannot_answer(vault, tmp_path, monkeypatch):
    """Refuse rather than record a repository as a plain directory with no remote."""
    root = tmp_path / "some-repo"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)

    _hide_git(tmp_path, monkeypatch)

    result = runner.invoke(app, ["project", "register", "--cwd", str(root)])
    assert result.exit_code != 0
    assert "cannot tell whether" in result.output
    assert not (vault / "_system" / "registry.toml").exists()


def _write_malformed_registry(vault) -> None:
    """Write a registry.toml that parses as TOML but fails registry validation."""
    system_dir = vault / "_system"
    system_dir.mkdir(parents=True, exist_ok=True)
    (system_dir / "registry.toml").write_text(
        '[projects.demo]\nremotes = "not-a-list"\nroot = "x"\n'
    )


def test_project_reports_a_malformed_registry(vault, repo):
    """Report the offending file and exit non-zero instead of crashing."""
    _write_malformed_registry(vault)
    result = runner.invoke(app, ["project", "--cwd", str(repo)])
    assert result.exit_code != 0
    assert "registry.toml" in result.output
    assert "malformed" in result.output


def test_project_reports_a_malformed_roots_file(vault, repo):
    """Name the machine-local roots file, not the registry, when it is the broken one."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    roots.roots_path().write_text("not = valid = toml\n", encoding="utf-8")

    result = runner.invoke(app, ["project", "--cwd", str(repo)])

    assert result.exit_code != 0
    assert "roots.toml" in result.output
    assert "registry.toml" not in result.output


def test_project_register_reports_a_malformed_registry(vault, repo):
    """Report the offending file and exit non-zero instead of crashing."""
    _write_malformed_registry(vault)
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    assert result.exit_code != 0
    assert "registry.toml" in result.output
    assert "malformed" in result.output


def _write_syntactically_invalid_registry(vault) -> None:
    """Write a registry.toml that is not valid TOML at all."""
    system_dir = vault / "_system"
    system_dir.mkdir(parents=True, exist_ok=True)
    (system_dir / "registry.toml").write_text("this is not [ valid toml")


def test_project_reports_a_syntactically_invalid_registry(vault, repo):
    """Report a clean message and exit non-zero rather than a raw traceback."""
    _write_syntactically_invalid_registry(vault)
    result = runner.invoke(app, ["project", "--cwd", str(repo)])
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "registry.toml" in result.output
    assert "not valid TOML" in result.output


def test_project_register_reports_a_syntactically_invalid_registry(vault, repo):
    """Report a clean message and exit non-zero rather than a raw traceback."""
    _write_syntactically_invalid_registry(vault)
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "registry.toml" in result.output
    assert "not valid TOML" in result.output


def test_project_refuses_an_empty_slug(vault, repo):
    """Reject a blank --slug explicitly rather than silently deriving one instead."""
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo), "--slug", "  "])
    assert result.exit_code != 0
    assert "must not be empty" in result.output


def test_project_refuses_a_slug_that_would_escape_the_vault(vault, repo):
    """Reject a slug carrying path separators before it can name a directory."""
    result = runner.invoke(
        app, ["project", "register", "--cwd", str(repo), "--slug", "../../pwned"]
    )
    assert result.exit_code != 0
    assert "lowercase letters" in result.output
    assert not (vault.parent / "pwned").exists()
    assert not (vault / "_system" / "registry.toml").exists()


def test_project_refuses_a_slug_that_is_not_kebab_case(vault, repo):
    """Reject rather than quietly rewrite a slug, and name the acceptable form."""
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo), "--slug", "My Repo"])
    assert result.exit_code != 0
    assert "--slug my-repo" in result.output


def test_project_refuses_a_slug_with_no_usable_characters(vault, repo):
    """Reject a slug that normalizes to nothing rather than suggesting an empty form."""
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo), "--slug", "???"])
    assert result.exit_code != 0
    assert "lowercase letters" in result.output


def test_project_warns_when_nesting_inside_another_project(vault, tmp_path):
    """Allow a nested registration but report it, since an accident looks like an intention."""
    outer = tmp_path / "outer"
    inner = outer / "nested" / "inner"
    inner.mkdir(parents=True)
    runner.invoke(app, ["project", "register", "--cwd", str(outer)])

    result = runner.invoke(app, ["project", "register", "--cwd", str(inner)])
    assert result.exit_code == 0
    # pp.warning writes to stderr; .output is the combined stream a user would see.
    assert "sits inside project 'outer'" in result.output
    assert "'inner' now wins" in result.output

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(inner), "--json"]).stdout)
    assert payload["slug"] == "inner"


def test_project_does_not_warn_outside_every_registered_project(vault, tmp_path):
    """Stay quiet for the ordinary case, so the warning keeps meaning something."""
    outer = tmp_path / "outer"
    outer.mkdir()
    runner.invoke(app, ["project", "register", "--cwd", str(outer)])

    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    result = runner.invoke(app, ["project", "register", "--cwd", str(unrelated)])
    assert result.exit_code == 0
    assert "sits inside project" not in result.output


def test_project_slugifies_a_remote_derived_slug(vault, tmp_path):
    """Hold a derived slug to the same form an explicit --slug must already have."""
    root = tmp_path / "checkout"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=root)
    _run("remote", "add", "origin", "git@github.com:n/My.Repo.git", cwd=root)

    result = runner.invoke(app, ["project", "register", "--cwd", str(root)])
    assert result.exit_code == 0
    assert "my-repo" in result.output

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(root), "--json"]).stdout)
    assert payload["slug"] == "my-repo"


def test_project_slugifies_a_directory_derived_slug(vault, tmp_path):
    """Slugify a directory name, which is likelier than a repository name to need it."""
    root = tmp_path / "My Notes Dir"
    root.mkdir()

    result = runner.invoke(app, ["project", "register", "--cwd", str(root)])
    assert result.exit_code == 0
    assert "my-notes-dir" in result.output

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(root), "--json"]).stdout)
    assert payload["slug"] == "my-notes-dir"


def test_project_reports_a_directory_name_that_yields_no_slug(vault, tmp_path):
    """Name --slug as the remedy rather than failing on an empty slug."""
    root = tmp_path / "???"
    root.mkdir()

    result = runner.invoke(app, ["project", "register", "--cwd", str(root)])
    assert result.exit_code != 0
    assert "Traceback" not in result.output
    assert "--slug" in result.output
    assert not (vault / "_system" / "registry.toml").exists()


def test_project_json_names_the_project_directory(vault, repo):
    """Report the folder every project-scoped location lives under."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    result = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])
    payload = json.loads(result.stdout)

    assert payload["project_dir"] == str(vault / "projects" / "demo")
    assert payload["paths"]["logs"].startswith(payload["project_dir"])
    assert payload["paths"]["local"] == str(vault / "projects" / "demo" / "local")


def test_project_json_has_no_project_directory_when_unregistered(vault, repo):
    """Report no project directory for a directory that has not been registered."""
    result = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])

    assert json.loads(result.stdout)["project_dir"] is None


def test_project_json_keeps_the_payload_the_hook_reads(vault, repo):
    """Hold the shape `hooks/sessionhooks/vaultcli.py` parses, field for field."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(repo), "--json"]).stdout)

    assert set(payload) == {
        "slug",
        "registered",
        "repo_root",
        "is_worktree",
        "project_dir",
        "paths",
        "remotes",
        "excluded",
        "exclude_problems",
    }
    assert payload["slug"] == "demo"
    assert payload["registered"] is True


@pytest.mark.parametrize("register_first", [True, False])
def test_project_json_names_the_checkout_remotes(vault, repo, register_first):
    """Name the checkout's normalized remotes, so the hook can tell what identifies it."""
    if register_first:
        runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(repo), "--json"]).stdout)

    assert payload["remotes"] == [registry.normalize_remote(REMOTE)]


def test_project_reports_unregistered_and_exits_non_zero(vault, repo):
    """Report unregistered and exit non-zero, so a caller can branch on the exit code."""
    result = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])
    assert result.exit_code != 0
    assert json.loads(result.stdout)["registered"] is False


def test_project_refuses_slug_without_register(vault, repo):
    """A slug is permanent once notes carry it, so it is set once and never edited."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    result = runner.invoke(app, ["project", "--cwd", str(repo), "--slug", "renamed"])

    assert result.exit_code != 0
    assert "--slug applies only with --register" in result.output


def test_project_register_refuses_a_second_registration(vault, repo):
    """Guard the accidental case, which looks exactly like the deliberate one."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    result = runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    assert result.exit_code != 0
    assert "already registered" in result.output


def test_project_prose_reports_the_registered_root_not_the_directory_asked_about(vault, tmp_path):
    """Name the root the entry holds, since a directory outside git resolves by prefix."""
    plain = tmp_path / "notes-dir"
    deep = plain / "a" / "b"
    deep.mkdir(parents=True)
    runner.invoke(app, ["project", "register", "--cwd", str(plain)])

    result = runner.invoke(app, ["project", "--cwd", str(deep)])

    assert result.exit_code == 0
    assert f"root: {plain}" in result.output


def test_project_register_creates_the_project_folder_and_its_fields(vault, repo):
    """Create the folder at registration, since the sweep runs inside it before any page exists."""
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    assert result.exit_code == 0
    assert paths_lib.project_dir(vault, "demo").is_dir()
    assert paths_lib.learnings_dir(vault, "demo").is_dir()
    assert paths_lib.logs_dir(vault, "demo").is_dir()


def test_project_mark_reviewed_records_today(vault, repo):
    """Verify --mark-reviewed stamps today's date on the resolved project."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    result = runner.invoke(app, ["project", "mark-reviewed", "--cwd", str(repo)])

    assert result.exit_code == 0
    assert registry.load(vault)["demo"].reviewed == today()
    assert result.output == f"✓ reviewed 'demo'\n  └─ root: {repo}\n"


def test_project_mark_reviewed_json_reports_the_project(vault, repo):
    """Verify --mark-reviewed --json records the date and prints the project payload."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    result = runner.invoke(app, ["project", "mark-reviewed", "--json", "--cwd", str(repo)])

    assert result.exit_code == 0
    assert registry.load(vault)["demo"].reviewed == today()
    payload = json.loads(result.stdout)
    assert payload["slug"] == "demo"
    assert payload["registered"] is True
    assert payload["paths"] == paths_lib.project_paths(vault, "demo")


def test_register_keeps_another_projects_reviewed_date(vault, repo, tmp_path):
    """Verify registering a second project does not drop the first one's review date."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    runner.invoke(app, ["project", "mark-reviewed", "--cwd", str(repo)])
    other = tmp_path / "other"
    other.mkdir()

    result = runner.invoke(app, ["project", "register", "--cwd", str(other)])

    assert result.exit_code == 0
    assert registry.load(vault)["demo"].reviewed == today()


def test_project_mark_reviewed_outside_a_project_fails(vault, tmp_path):
    """Verify --mark-reviewed in an unregistered directory exits 1 and writes nothing."""
    stray = tmp_path / "stray"
    stray.mkdir()

    result = runner.invoke(app, ["project", "mark-reviewed", "--cwd", str(stray)])

    assert result.exit_code == 1
    assert registry.load(vault) == {}


def test_project_mark_reviewed_with_register_fails(vault, repo):
    """Verify --mark-reviewed cannot be combined with --register."""
    result = runner.invoke(app, ["project", "--mark-reviewed", "--register", "--cwd", str(repo)])

    assert result.exit_code == 1
    assert registry.load(vault) == {}


def test_project_mark_reviewed_with_slug_fails(vault, repo):
    """Verify --mark-reviewed cannot be combined with --slug."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    before = registry.load(vault)

    result = runner.invoke(app, ["project", "--mark-reviewed", "--slug", "x", "--cwd", str(repo)])

    assert result.exit_code == 1
    assert registry.load(vault) == before
    assert before["demo"].reviewed == ""


def _lock_is_free(directory) -> bool:
    """Report whether a non-blocking exclusive flock on `directory` succeeds right now."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    finally:
        os.close(fd)
    return True


def test_register_saves_the_registry_under_the_lock(vault, tmp_path, monkeypatch):
    """Verify registration writes the registry only while it holds the `_system/` lock."""
    # Given a save that records whether another writer could take the lock
    held: list[bool] = []
    real_save = registry.save

    def _probing_save(root, projects) -> None:
        held.append(not _lock_is_free(root / paths_lib.SYSTEM_DIR))
        real_save(root, projects)

    monkeypatch.setattr(registry, "save", _probing_save)
    project = tmp_path / "plain-dir"
    project.mkdir()
    # When registering a directory
    result = runner.invoke(app, ["project", "register", "--cwd", str(project)])
    # Then the registry was written under the lock
    assert result.exit_code == 0, result.output
    assert held == [True]


# Registers one directory with `registry.save` slowed down, so two of these started
# together overlap inside the read-modify-write unless the lock serializes them.
_SLOW_REGISTER = """
import sys, time
from sessionmemory.lib import registry
real_save = registry.save
def slow_save(vault, projects):
    time.sleep(0.5)
    real_save(vault, projects)
registry.save = slow_save
from sessionmemory.cli import app
app(["project", "register", "--cwd", sys.argv[1]])
"""


def test_concurrent_registrations_keep_both_entries(vault, tmp_path):
    """Verify two processes registering different projects at once lose neither entry."""
    # Given two plain directories and an environment pointing at the vault
    dirs = [tmp_path / "first-project", tmp_path / "second-project"]
    for directory in dirs:
        directory.mkdir()
    env = {**os.environ, "SESSIONMEMORY_VAULT": str(vault)}
    # When both register at the same moment
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", _SLOW_REGISTER, str(directory)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for directory in dirs
    ]
    for proc in procs:
        _, stderr = proc.communicate(timeout=60)
        assert proc.returncode == 0, stderr.decode()
    # Then the registry holds both
    assert sorted(registry.load(vault)) == ["first-project", "second-project"]


def test_project_deprecated_register_flag_still_registers(vault, repo):
    """Verify --register still registers and prints the payload, with a warning on stderr."""
    result = runner.invoke(app, ["project", "--register", "--cwd", str(repo), "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["slug"] == "demo"
    assert "project register" in result.stderr


def test_project_deprecated_register_flag_takes_a_slug(vault, repo):
    """Verify the deprecated --register keeps honoring --slug."""
    runner.invoke(app, ["project", "--register", "--slug", "custom", "--cwd", str(repo)])

    assert "custom" in registry.load(vault)


def test_project_deprecated_mark_reviewed_flag_still_records_today(vault, repo):
    """Verify --mark-reviewed still stamps today's date, with a warning on stderr."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])

    result = runner.invoke(app, ["project", "--mark-reviewed", "--cwd", str(repo)])

    assert result.exit_code == 0, result.output
    assert registry.load(vault)["demo"].reviewed == today()
    assert "project mark-reviewed" in result.stderr


def test_project_register_takes_the_short_cwd_alias(vault, repo):
    """Verify -C names the directory the way --cwd does."""
    result = runner.invoke(app, ["project", "register", "-C", str(repo)])

    assert result.exit_code == 0, result.output
    assert "demo" in registry.load(vault)


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(["--cwd", "{repo}", "register"], id="cwd"),
        pytest.param(["--json", "register", "--cwd", "{repo}"], id="json"),
        pytest.param(["--cwd", "{repo}", "mark-reviewed"], id="mark-reviewed"),
    ],
)
def test_project_refuses_group_options_before_a_subcommand(vault, repo, arguments):
    """Verify an option placed before a subcommand fails rather than being dropped."""
    argv = [arg.format(repo=repo) for arg in arguments]

    result = runner.invoke(app, ["project", *argv])

    assert result.exit_code == 1
    assert "go after it" in result.output
    assert registry.load(vault) == {}


def test_require_project_on_a_terminal_offers_to_register(vault, repo, on_terminal):
    """Verify a command in an unregistered directory on a terminal offers to register it."""
    asked = on_terminal({"registered project": "Yes"})

    result = runner.invoke(app, ["path", "project", "--cwd", str(repo)])

    assert result.exit_code == 0, result.output
    assert asked == [f"{repo} is not a registered project. Register it as 'demo'?"]
    assert "demo" in registry.load(vault)
    assert result.stdout.strip().endswith("projects/demo")


def test_require_project_on_a_terminal_declined_exits_one(vault, repo, on_terminal):
    """Verify declining registration stops the command without naming another command."""
    on_terminal({"registered project": "No"})

    result = runner.invoke(app, ["path", "project", "--cwd", str(repo)])

    assert result.exit_code == 1
    assert "run:" not in result.output
    assert "demo" not in registry.load(vault)


def test_project_view_on_a_terminal_offers_to_register(vault, repo, on_terminal):
    """Verify viewing an unregistered directory on a terminal offers to register it."""
    on_terminal({"registered project": "Yes"})

    result = runner.invoke(app, ["project", "--cwd", str(repo)])

    assert result.exit_code == 0, result.output
    assert "demo" in registry.load(vault)


def test_register_on_a_terminal_asks_for_another_slug_when_taken(
    vault, repo, tmp_path, on_terminal
):
    """Verify a taken derived slug on a terminal prompts for another and registers under it."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    # A second repository named like the first, so its derived slug is taken.
    other = tmp_path / "elsewhere" / "demo"
    other.mkdir(parents=True)
    _run("init", "-q", ".", cwd=other)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=other)
    on_terminal({})

    result = runner.invoke(app, ["project", "register", "--cwd", str(other)], input="other-demo\n")

    assert result.exit_code == 0, result.output
    assert "already in use" in result.output
    assert registry.load(vault)["other-demo"].root == str(other.resolve())


def test_register_on_a_terminal_asks_again_after_a_malformed_slug(
    vault, repo, tmp_path, on_terminal
):
    """Verify a typed slug that is not slug-shaped is asked for again, not refused."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    # A second repository named like the first, so its derived slug is taken.
    other = tmp_path / "elsewhere" / "demo"
    other.mkdir(parents=True)
    _run("init", "-q", ".", cwd=other)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=other)
    on_terminal({})

    result = runner.invoke(
        app,
        ["project", "register", "--cwd", str(other)],
        input="Other Demo\nother-demo\n",
    )

    assert result.exit_code == 0, result.output
    assert "not a slug" in result.output
    assert registry.load(vault)["other-demo"].root == str(other.resolve())


def test_register_on_a_terminal_cancelled_slug_prompt_exits_one(vault, repo, tmp_path, on_terminal):
    """Verify cancelling the slug prompt registers nothing and exits 1 without a traceback."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    other = tmp_path / "other"
    other.mkdir()
    _run("init", "-q", ".", cwd=other)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=other)
    on_terminal({})

    result = runner.invoke(app, ["project", "register", "--cwd", str(other), "--slug", "demo"])

    assert result.exit_code == 1
    assert not isinstance(result.exception, AttributeError)
    assert list(registry.load(vault)) == ["demo"]


def _plain_folder(tmp_path: Path, name: str) -> Path:
    """Create an empty folder outside git, so it can only resolve by its path."""
    folder = tmp_path / name
    folder.mkdir()
    return folder


def test_register_connects_on_a_second_machine(vault, tmp_path, switch_machine):
    """Connect a folder to a project another machine registered, then resolve it."""
    first = _plain_folder(tmp_path, "ops")
    assert runner.invoke(app, ["project", "register", "--cwd", str(first)]).exit_code == 0
    switch_machine()
    second = _plain_folder(tmp_path, "workspace")

    result = runner.invoke(app, ["project", "register", "--cwd", str(second), "--slug", "ops"])

    assert result.exit_code == 0, result.output
    assert "connected to 'ops'" in result.output
    payload = json.loads(runner.invoke(app, ["project", "--cwd", str(second), "--json"]).stdout)
    assert payload["slug"] == "ops"


def test_register_json_reports_a_connection(vault, tmp_path, switch_machine):
    """Mark a connection in the JSON payload, so a caller can tell it from a registration."""
    first = _plain_folder(tmp_path, "ops")
    runner.invoke(app, ["project", "register", "--cwd", str(first)])
    switch_machine()
    second = _plain_folder(tmp_path, "workspace")

    result = runner.invoke(
        app, ["project", "register", "--cwd", str(second), "--slug", "ops", "--json"]
    )

    assert json.loads(result.stdout)["connected"] is True


def test_register_json_reports_a_new_registration_as_not_connected(vault, tmp_path):
    """Give the register payload one shape, with `connected` false for a new project."""
    folder = _plain_folder(tmp_path, "ops")

    result = runner.invoke(app, ["project", "register", "--cwd", str(folder), "--json"])

    assert json.loads(result.stdout)["connected"] is False


@pytest.mark.parametrize(("second_machine", "hint_shown"), [(True, True), (False, False)])
def test_register_without_slug_shows_the_connect_hint(
    vault, tmp_path, switch_machine, second_machine, hint_shown
):
    """Name the connect command only when the taken slug's project is not on this machine."""
    (tmp_path / "m1").mkdir()
    first = _plain_folder(tmp_path / "m1", "ops")
    runner.invoke(app, ["project", "register", "--cwd", str(first)])
    if second_machine:
        switch_machine()
    second = _plain_folder(tmp_path, "ops")

    result = runner.invoke(app, ["project", "register", "--cwd", str(second)])

    assert result.exit_code == 1
    assert ("run: sessionmemory project register --slug ops" in result.output) is hint_shown


def test_an_explicit_taken_slug_never_asks_for_another(vault, tmp_path, monkeypatch, on_terminal):
    """Refuse or connect an explicit slug as given, never prompting for a different one."""
    first = _plain_folder(tmp_path, "ops")
    runner.invoke(app, ["project", "register", "--cwd", str(first)])
    asked = on_terminal({})
    monkeypatch.setattr(_common, "ask_text", lambda *_a, **_k: pytest.fail("prompted for a slug"))

    result = runner.invoke(
        app, ["project", "register", "--cwd", str(_plain_folder(tmp_path, "w")), "--slug", "ops"]
    )

    assert result.exit_code == 1
    assert "'ops' already has a root on this machine" in result.output
    assert asked == []


def test_register_on_a_terminal_names_the_connect_command(
    vault, tmp_path, switch_machine, on_terminal
):
    """Show the connect command beside the prompt when the taken slug is not on this machine."""
    (tmp_path / "m1").mkdir()
    runner.invoke(app, ["project", "register", "--cwd", str(_plain_folder(tmp_path / "m1", "ops"))])
    switch_machine()
    on_terminal({})

    result = runner.invoke(
        app,
        ["project", "register", "--cwd", str(_plain_folder(tmp_path, "ops"))],
        input="ops-two\n",
    )

    assert result.exit_code == 0, result.output
    assert "run: sessionmemory project register --slug ops" in result.output


def test_an_unwritable_roots_file_fails_cleanly(vault, repo, tmp_path, monkeypatch):
    """Report a roots file this machine cannot write by name, never with a traceback."""
    assert runner.invoke(app, ["project", "register", "--cwd", str(repo)]).exit_code == 0
    state = tmp_path / "read-only-state"
    state.mkdir(mode=0o500)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))

    result = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])

    assert result.exit_code == 1
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "roots.toml cannot be written" in result.output


def test_a_remote_added_after_registration_reaches_the_registry(vault, tmp_path):
    """Record a remote a project gets after it is registered, so other machines can find it."""
    root = tmp_path / "local-first"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=root)
    assert runner.invoke(app, ["project", "register", "--cwd", str(root)]).exit_code == 0
    _run("remote", "add", "origin", REMOTE, cwd=root)

    result = runner.invoke(app, ["project", "--cwd", str(root), "--json"])

    assert json.loads(result.stdout)["slug"] == "local-first"
    assert registry.load(vault)["local-first"].remotes == (registry.normalize_remote(REMOTE),)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_an_unsaved_remote_warns_without_failing_the_command(vault, tmp_path):
    """Keep a command's output intact and warn on stderr when the registry is read-only."""
    root = tmp_path / "local-first"
    root.mkdir()
    _run("init", "-q", ".", cwd=root)
    _run("commit", "-q", "--allow-empty", "-m", "init", cwd=root)
    assert runner.invoke(app, ["project", "register", "--cwd", str(root)]).exit_code == 0
    _run("remote", "add", "origin", REMOTE, cwd=root)
    system = vault / paths_lib.SYSTEM_DIR
    system.chmod(0o555)
    try:
        result = runner.invoke(app, ["project", "--cwd", str(root), "--json"])
    finally:
        system.chmod(0o755)

    assert result.exit_code == 0
    assert json.loads(result.stdout)["slug"] == "local-first"
    assert "could not add remotes" in result.stderr


def _registered_slug(repo: Path) -> str:
    result = runner.invoke(app, ["project", "register", "--cwd", str(repo), "--json"])
    assert result.exit_code == 0
    return json.loads(result.stdout)["slug"]


@pytest.fixture
def outside(tmp_path, monkeypatch) -> Path:
    """Run from a directory outside every checkout."""
    path = tmp_path / "elsewhere"
    path.mkdir()
    monkeypatch.chdir(path)
    return path


def test_project_remove_with_yes_removes_the_project(vault, repo, outside):
    """Verify `--yes` removes the registry entry and the folder, and reports both."""
    slug = _registered_slug(repo)
    folder = paths_lib.project_dir(vault, slug)
    shutil.rmtree(repo)

    result = runner.invoke(app, ["project", "remove", slug, "--yes", "--json"])

    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["slug"] == slug
    assert payload["folder"] == str(folder)
    assert payload["root"] == str(repo)
    assert set(payload["files"]) == {"learnings", "logs", "specs", "other"}
    assert slug not in registry.load(vault)
    assert not folder.exists()


def test_project_remove_needs_yes_without_a_terminal(vault, repo, outside, monkeypatch):
    """Verify a caller that cannot answer a prompt must pass `--yes`."""
    slug = _registered_slug(repo)
    monkeypatch.setattr(_common, "interactive", lambda: False)

    result = runner.invoke(app, ["project", "remove", slug])

    assert result.exit_code == 1
    assert "--yes" in result.stderr
    assert paths_lib.project_dir(vault, slug).is_dir()


@pytest.mark.parametrize("agreed", [True, False])
def test_project_remove_asks_at_a_terminal(vault, repo, outside, monkeypatch, agreed):
    """Verify a person at a terminal decides, and a no removes nothing."""
    slug = _registered_slug(repo)
    shutil.rmtree(repo)
    monkeypatch.setattr(_common, "interactive", lambda: True)
    monkeypatch.setattr(_common, "confirm", lambda **_: agreed)

    result = runner.invoke(app, ["project", "remove", slug])

    assert result.exit_code == (0 if agreed else 1)
    assert paths_lib.project_dir(vault, slug).exists() is not agreed
    assert (slug in registry.load(vault)) is not agreed


def test_project_remove_warns_when_the_checkout_remains(vault, repo, outside):
    """Verify a checkout left on disk is named, since a session there registers it again."""
    slug = _registered_slug(repo)

    result = runner.invoke(app, ["project", "remove", slug, "--yes"])

    assert result.exit_code == 0
    assert str(repo) in result.stderr
    assert "register" in result.stderr


def test_project_remove_refuses_an_unknown_slug(vault, outside):
    """Verify a slug the registry does not hold is refused by name."""
    result = runner.invoke(app, ["project", "remove", "old-service", "--yes"])

    assert result.exit_code == 1
    assert "old-service" in result.stderr


def test_project_remove_json_reports_a_missing_folder(vault, repo, outside):
    """Verify a project with no vault folder reports `folder` as null."""
    slug = _registered_slug(repo)
    shutil.rmtree(paths_lib.project_dir(vault, slug))

    result = runner.invoke(app, ["project", "remove", slug, "--yes", "--json"])

    assert result.exit_code == 0
    assert json.loads(result.stdout)["folder"] is None


def test_project_remove_reports_a_failed_delete(vault, repo, outside, monkeypatch):
    """Verify a folder that fails to delete exits 1 with a message, not a traceback."""
    slug = _registered_slug(repo)

    def fail(path: Path) -> None:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(shutil, "rmtree", fail)

    result = runner.invoke(app, ["project", "remove", slug, "--yes"])

    assert result.exit_code == 1
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert str(paths_lib.project_dir(vault, slug)) in result.stderr


def test_an_excluded_folder_is_reported_and_never_registered(
    vault, repo, on_terminal, write_exclude
):
    """Verify no command registers an excluded folder or offers to."""
    write_exclude(str(repo))

    shown = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])
    refused = runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    needs_project = runner.invoke(app, ["path", "project", "--cwd", str(repo)])

    payload = json.loads(shown.stdout)
    assert (payload["excluded"], payload["registered"]) == (True, False)
    assert payload["exclude_problems"] == []
    assert refused.exit_code == 1
    assert needs_project.exit_code == 1
    assert "project register" not in needs_project.output

    asked = on_terminal({})
    assert runner.invoke(app, ["project", "--cwd", str(repo)]).exit_code == 1
    assert asked == []
    assert registry.load(vault) == {}


def test_a_registered_excluded_folder_still_answers_by_hand(vault, repo, write_exclude):
    """Verify a person can read an excluded project's pages before removing it."""
    runner.invoke(app, ["project", "register", "--cwd", str(repo)])
    write_exclude(str(repo))

    shown = runner.invoke(app, ["project", "--cwd", str(repo), "--json"])
    searched = runner.invoke(app, ["search", "anything", "--cwd", str(repo)])

    assert shown.exit_code == 0
    payload = json.loads(shown.stdout)
    assert (payload["slug"], payload["excluded"]) == ("demo", True)
    assert searched.exit_code == 0


def test_project_remove_of_an_excluded_checkout_does_not_warn(vault, repo, outside, write_exclude):
    """Verify no warning that a session registers it again, since exclusion prevents that."""
    slug = _registered_slug(repo)
    write_exclude(str(repo))

    result = runner.invoke(app, ["project", "remove", slug, "--yes"])

    assert result.exit_code == 0, result.output
    assert "registers it again" not in result.output
