"""Tests for keeping the vault in step with its git remote.

Every case runs real git against a bare repository standing in for the remote, with two
clones standing in for two machines.
"""

from __future__ import annotations

import errno
import fcntl
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from sessionhooks import locks as locks_module  # ty: ignore[unresolved-import]
from sessionhooks import sync as sync_module  # ty: ignore[unresolved-import]
from sessionhooks.locks import Lock  # ty: ignore[unresolved-import]
from sessionhooks.store import LOCK_NAME, state_root  # ty: ignore[unresolved-import]
from sessionhooks.sync import NOTICE_LEAD, sync_lock_path, sync_vault  # ty: ignore[unresolved-import]

from tests._env import clean_environ
from tests.plugin._git_factory import commit_file, git, identify, push_file

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@dataclass(frozen=True)
class Machines:
    """A bare remote and two clones of it, as two machines sharing one vault."""

    remote: Path
    a: Path
    b: Path
    env: dict[str, str]

    def remote_head(self) -> str:
        return git("rev-parse", "main", cwd=self.remote)


@pytest.fixture
def machines(tmp_path: Path) -> Machines:
    """Build a remote holding one vault commit, cloned onto two machines."""
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    a = tmp_path / "a"
    git("clone", "-q", str(remote), str(a), cwd=tmp_path)
    identify(a)
    git("checkout", "-q", "-b", "main", cwd=a)
    commit_file(a, "_system/vault.toml", "vault\n")
    commit_file(a, "projects/p/backlog.md", "- one\n")
    git("push", "-q", "-u", "origin", "main", cwd=a)
    b = tmp_path / "b"
    git("clone", "-q", str(remote), str(b), cwd=tmp_path)
    identify(b)
    env = {**clean_environ(), "XDG_STATE_HOME": str(tmp_path / "state")}
    return Machines(remote=remote, a=a, b=b, env=env)


def _ahead(m: Machines) -> None:
    commit_file(m.a, "projects/p/logs/a.md", "a\n")


def _behind(m: Machines) -> None:
    push_file(m.b, "projects/p/logs/b.md", "b\n")


def _diverged_clean(m: Machines) -> None:
    _behind(m)
    _ahead(m)


def _diverged_conflict(m: Machines) -> None:
    push_file(m.b, "projects/p/backlog.md", "- from b\n")
    commit_file(m.a, "projects/p/backlog.md", "- from a\n")


def _no_upstream(m: Machines) -> None:
    _ahead(m)
    git("branch", "--unset-upstream", cwd=m.a)


def _uncommitted(m: Machines) -> None:
    _ahead(m)
    (m.a / "projects/p/backlog.md").write_text("- edited\n", encoding="utf-8")


def _detached(m: Machines) -> None:
    _ahead(m)
    git("checkout", "-q", "--detach", cwd=m.a)


@dataclass(frozen=True)
class Case:
    """One starting state for machine a and what a sync there must do."""

    setup: Callable[[Machines], None]
    pulled: bool
    pushed: bool
    notice: bool


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(Case(_ahead, pulled=False, pushed=True, notice=False), id="ahead"),
        pytest.param(Case(_behind, pulled=True, pushed=False, notice=False), id="behind"),
        pytest.param(Case(_diverged_clean, pulled=True, pushed=True, notice=False), id="diverged"),
        pytest.param(
            Case(_diverged_conflict, pulled=False, pushed=False, notice=True), id="conflict"
        ),
        pytest.param(Case(_no_upstream, pulled=False, pushed=False, notice=True), id="no-upstream"),
        pytest.param(Case(_uncommitted, pulled=False, pushed=True, notice=False), id="dirty"),
        pytest.param(Case(_detached, pulled=False, pushed=False, notice=False), id="detached"),
    ],
)
def test_sync_outcomes(machines: Machines, case: Case) -> None:
    """Verify each starting state pulls, pushes, or stops as the vault's state demands."""
    # Given machine a in the case's starting state
    case.setup(machines)
    remote_before = machines.remote_head()

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then it pulled and pushed exactly as expected, reports only what a person must fix,
    # and never touched an uncommitted edit
    assert (outcome.pulled, outcome.pushed) == (case.pulled, case.pushed)
    assert bool(outcome.notice) is case.notice
    if case.setup is _uncommitted:
        assert (machines.a / "projects/p/backlog.md").read_text(encoding="utf-8") == "- edited\n"
    if case.pushed:
        assert machines.remote_head() == git("rev-parse", "HEAD", cwd=machines.a)
    else:
        assert machines.remote_head() == remote_before


def test_a_diverged_vault_keeps_both_machines_pages_in_a_linear_history(
    machines: Machines,
) -> None:
    """Verify a clean divergence lands both machines' pages with no merge commit."""
    # Given each machine wrote its own page
    _diverged_clean(machines)

    # When a syncs and b pulls the result
    sync_vault(machines.a, env=machines.env)
    git("pull", "-q", "--ff-only", cwd=machines.b)

    # Then b holds both pages and the history has no merge
    assert (machines.b / "projects/p/logs/a.md").exists()
    assert (machines.b / "projects/p/logs/b.md").exists()
    assert git("rev-list", "--merges", "main", cwd=machines.remote) == ""


def test_a_conflict_names_the_file_and_leaves_the_vault_as_it_was(machines: Machines) -> None:
    """Verify a conflicting edit aborts the rebase and tells the person which file conflicts."""
    # Given both machines edited the backlog
    _diverged_conflict(machines)
    head_before = git("rev-parse", "HEAD", cwd=machines.a)

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then the notice names the file, and a is back where it started
    assert NOTICE_LEAD in outcome.notice
    assert "projects/p/backlog.md" in outcome.notice
    assert git("rev-parse", "HEAD", cwd=machines.a) == head_before
    assert (machines.a / "projects/p/backlog.md").read_text(encoding="utf-8") == "- from a\n"


def test_a_vault_with_no_remote_is_left_alone(tmp_path: Path) -> None:
    """Verify a vault created locally without a remote gets no sync and no notice."""
    # Given a vault repository with commits and no remote
    vault = tmp_path / "vault"
    vault.mkdir()
    git("init", "-q", "-b", "main", cwd=vault)
    identify(vault)
    commit_file(vault, "_system/vault.toml", "vault\n")
    env = {**clean_environ(), "XDG_STATE_HOME": str(tmp_path / "state")}

    # When it syncs
    outcome = sync_vault(vault, env=env)

    # Then nothing happens and nobody is told anything
    assert outcome.skip_reason
    assert outcome.notice == ""
    assert not sync_lock_path(vault, env=env).exists()


def test_a_vault_that_is_not_a_repository_is_left_alone(tmp_path: Path) -> None:
    """Verify a vault outside git gets no sync and no notice."""
    vault = tmp_path / "vault"
    vault.mkdir()
    env = {**clean_environ(), "XDG_STATE_HOME": str(tmp_path / "state")}

    outcome = sync_vault(vault, env=env)

    assert outcome.skip_reason
    assert outcome.notice == ""


def test_a_vault_inside_another_repository_is_left_alone(machines: Machines) -> None:
    """Verify sync never rebases or pushes a repository that is not the vault's own."""
    # Given machine a is ahead, and the vault is a folder inside its repository
    _ahead(machines)
    remote_before = machines.remote_head()

    # When that inner folder syncs
    outcome = sync_vault(machines.a / "projects", env=machines.env)

    # Then nothing moved
    assert outcome.skip_reason
    assert machines.remote_head() == remote_before


def test_a_held_sync_lock_skips(machines: Machines) -> None:
    """Verify a second sync on the same machine stands aside while one is running."""
    # Given machine a is ahead and another sync holds the lock
    _ahead(machines)
    remote_before = machines.remote_head()
    held = Lock(sync_lock_path(machines.a, env=machines.env))
    assert held.acquire()
    try:
        # When a syncs
        outcome = sync_vault(machines.a, env=machines.env)
    finally:
        held.release()

    # Then it skipped without pushing
    assert outcome.skip_reason
    assert machines.remote_head() == remote_before


def test_a_held_registry_lock_skips_moving_the_branch(machines: Machines) -> None:
    """Verify sync never rewrites the registry under a CLI command that is saving it."""
    # Given the remote moved, and a CLI command holds the registry lock
    _behind(machines)
    head_before = git("rev-parse", "HEAD", cwd=machines.a)
    fd = os.open(machines.a / "_system", os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        # When a syncs
        outcome = sync_vault(machines.a, env=machines.env)
    finally:
        os.close(fd)

    # Then it did not pull, and the next sync does
    assert outcome.skip_reason
    assert git("rev-parse", "HEAD", cwd=machines.a) == head_before
    assert sync_vault(machines.a, env=machines.env).pulled


def test_a_running_sweep_skips_unless_it_is_the_callers_own(machines: Machines) -> None:
    """Verify sync waits out another sweep's writes but runs inside the sweep that calls it."""
    # Given machine a is ahead and a sweep worker holds its lock
    _ahead(machines)
    sweep_lock = Lock(state_root(machines.env) / "proj" / LOCK_NAME)
    assert sweep_lock.acquire()
    try:
        # When a syncs from outside that sweep, then from inside it
        outside = sync_vault(machines.a, env=machines.env)
        inside = sync_vault(machines.a, env=machines.env, own_sweep_lock=sweep_lock.path)
    finally:
        sweep_lock.release()

    # Then only the sweep's own sync pushed
    assert outside.skip_reason
    assert inside.pushed


def test_unreachable_remote_reports_a_notice(machines: Machines) -> None:
    """Verify a remote that cannot be reached fails fast and tells the person."""
    # Given machine a is ahead and its remote points nowhere
    _ahead(machines)
    git("remote", "set-url", "origin", str(machines.a.parent / "gone.git"), cwd=machines.a)

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then it reports the failure
    assert NOTICE_LEAD in outcome.notice
    assert not outcome.pushed


def test_an_untracked_file_blocking_the_pull_is_named(machines: Machines) -> None:
    """Verify an untracked file in the way of an incoming page stops the sync cleanly."""
    # Given b pushed a page, and a has an untracked file at that path plus a commit of its own
    push_file(machines.b, "projects/p/new.md", "from b\n")
    _ahead(machines)
    blocker = machines.a / "projects/p/new.md"
    blocker.write_text("untracked on a\n", encoding="utf-8")

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then the person is told which file is in the way, nothing is mid-rebase, and the
    # untracked file is untouched
    assert NOTICE_LEAD in outcome.notice
    assert "projects/p/new.md" in outcome.notice
    assert blocker.read_text(encoding="utf-8") == "untracked on a\n"


def test_push_rejected_after_a_race_is_not_a_notice(
    machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a remote that moved between fetch and push waits for the next sync quietly."""
    # Given machine a is ahead, and b pushes just before a's push
    _ahead(machines)
    real_run_git = sync_module.run_git

    def racing_run_git(root: Path, *args: str, **kwargs: object) -> object:
        if args and args[0] == "push":
            _behind(machines)
        return real_run_git(root, *args, **kwargs)

    monkeypatch.setattr(sync_module, "run_git", racing_run_git)

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then the push failed without a notice, and the log line says so
    assert not outcome.pushed
    assert outcome.notice == ""
    assert outcome.describe()


def _edit_on(
    machines: Machines, monkeypatch: pytest.MonkeyPatch, *, before: str, path: str, text: str
) -> None:
    """Make another session write `path` in machine a just before the sync's `git <before>`."""
    real_run_git = sync_module.run_git

    def editing_run_git(root: Path, *args: str, **kwargs: object) -> object:
        if args[:1] == (before,):
            (machines.a / path).write_text(text, encoding="utf-8")
        return real_run_git(root, *args, **kwargs)

    monkeypatch.setattr(sync_module, "run_git", editing_run_git)


@pytest.mark.parametrize(
    ("setup", "edit_before", "pulls"),
    [(_diverged_conflict, "diff", False), (_behind, "reset", True)],
    ids=["after-a-conflict-stops-the-rebase", "during-a-clean-pull"],
)
def test_a_page_edited_while_the_sync_rebases_is_kept(
    machines: Machines,
    monkeypatch: pytest.MonkeyPatch,
    setup: Callable[[Machines], None],
    edit_before: str,
    *,
    pulls: bool,
) -> None:
    """Verify a page another session writes mid-sync survives, whether the rebase fails or not."""
    # Given a in the starting state, and another session that edits a tracked page mid-sync
    setup(machines)
    _edit_on(
        machines, monkeypatch, before=edit_before, path="_system/vault.toml", text="mid-sync\n"
    )

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then the edit is still there, and the pull happened only when it could
    assert (machines.a / "_system/vault.toml").read_text(encoding="utf-8") == "mid-sync\n"
    assert outcome.pulled is pulls


@pytest.mark.parametrize("setup", [_behind, _diverged_clean], ids=["behind", "diverged"])
def test_a_commit_made_during_the_sync_is_kept(
    machines: Machines, monkeypatch: pytest.MonkeyPatch, setup: Callable[[Machines], None]
) -> None:
    """Verify a commit another session makes mid-sync stays on the branch and on disk."""
    # Given a in the starting state, and another session that commits once the sync has
    # read the branch
    setup(machines)
    real_run_git = sync_module.run_git
    committed: list[str] = []

    def committing_run_git(root: Path, *args: str, **kwargs: object) -> object:
        if args[:1] == ("rev-list",) and not committed:
            commit_file(machines.a, "projects/p/logs/concurrent.md", "c\n")
            committed.append(git("rev-parse", "HEAD", cwd=machines.a))
        return real_run_git(root, *args, **kwargs)

    monkeypatch.setattr(sync_module, "run_git", committing_run_git)

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then the concurrent commit is still on a's branch and its file is still there
    assert not outcome.pulled
    assert git("rev-parse", "HEAD", cwd=machines.a) == committed[0]
    assert (machines.a / "projects/p/logs/concurrent.md").exists()


def test_a_push_the_remote_declines_names_git_s_reason(machines: Machines) -> None:
    """Verify a push refused by the remote reports git's reason, not the remote's address."""
    # Given machine a is ahead, and the remote refuses every push
    _ahead(machines)
    hook = machines.remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'protected branch' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then the notice carries the refusal, not the "To <url>" header line
    assert NOTICE_LEAD in outcome.notice
    assert "To " not in outcome.notice.split(":", 1)[1].split(".", 1)[0]
    assert "rejected" in outcome.notice or "declined" in outcome.notice


def test_the_fetch_runs_without_holding_the_registry_lock(
    machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a slow fetch never keeps a CLI command from writing the registry."""
    # Given machine a is behind, and a probe that tries the registry lock during the fetch
    _behind(machines)
    real_run_git = sync_module.run_git
    lock_free_during_fetch: list[bool] = []

    def probing_run_git(root: Path, *args: str, **kwargs: object) -> object:
        if args[:1] == ("fetch",):
            fd = os.open(machines.a / "_system", os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                lock_free_during_fetch.append(True)
            except BlockingIOError:
                lock_free_during_fetch.append(False)
            finally:
                os.close(fd)
        return real_run_git(root, *args, **kwargs)

    monkeypatch.setattr(sync_module, "run_git", probing_run_git)

    # When a syncs
    sync_vault(machines.a, env=machines.env)

    # Then the registry lock was free while the fetch ran
    assert lock_free_during_fetch == [True]


def test_a_registry_lock_that_cannot_be_taken_is_not_reported_as_busy(
    machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a lock failure other than contention says so in the log."""
    # Given machine a is behind, and flock fails for a reason other than another holder
    _behind(machines)

    def failing_flock(_fd: int, _op: int) -> None:
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(locks_module.fcntl, "flock", failing_flock)

    # When a syncs
    outcome = sync_vault(machines.a, env=machines.env)

    # Then it skips, naming the lock failure rather than a busy registry
    assert "No locks available" in outcome.skip_reason
