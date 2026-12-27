"""End-to-end tests for the three thin hook scripts (env-isolated subprocesses).

Every case sets XDG_STATE_HOME under tmp_path and overrides
CLAUDE_PROJECT_DIR so a script can never read the machine's real plugin state.
Sweep cases set SESSIONMEMORY_HEADLESS=1 or stay below the exchange threshold so no
real `claude` is ever spawned and no worker is ever forked.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import pytest
import sessionend  # ty: ignore[unresolved-import]
import sessionstart  # ty: ignore[unresolved-import]
from sessionhooks import excluded_sessions  # ty: ignore[unresolved-import]
from sessionhooks.config import SessionMemoryConfig  # ty: ignore[unresolved-import]
from sessionhooks.failed_sweeps import FailedSweeps  # ty: ignore[unresolved-import]
from sessionhooks.locks import Lock  # ty: ignore[unresolved-import]
from sessionhooks.store import Store  # ty: ignore[unresolved-import]
from sessionhooks.sweep import SWEEP_ENABLED_ENV  # ty: ignore[unresolved-import]
from sessionhooks.sync import NOTICE_LEAD  # ty: ignore[unresolved-import]
from sessionhooks.transcript import (  # ty: ignore[unresolved-import]
    ENTRYPOINT_ENV,
    HEADLESS_ENTRYPOINT,
)
from sessionhooks.vaultcli import ROOT_ENV  # ty: ignore[unresolved-import]

from sessionmemory.lib import field, registry
from sessionmemory.lib.bootstrap import initialize
from tests._env import clean_environ
from tests.plugin._failed_sweep_factory import failed_sweep
from tests.plugin._git_factory import git, identify, push_file
from tests.plugin.conftest import hooks_log_text

if TYPE_CHECKING:
    from types import ModuleType

HOOKS = Path(__file__).resolve().parent.parent.parent / "hooks"

# Dropped so the developer's own environment can never change a case's intent:
# the recursion guard (a case that needs it sets it via env_overrides), the switch that
# turns a session's sweeps off, how the session running the suite was started, and the
# vault root, without which a machine that exports one would have every hook test read
# and write the real vault. (clean_environ also drops the git location vars so a hook
# resolves the tmp project, not the checkout the suite runs from.)
_AMBIENT = frozenset({"SESSIONMEMORY_HEADLESS", SWEEP_ENABLED_ENV, ENTRYPOINT_ENV, ROOT_ENV})


def _run(
    stage: str, payload: dict, env_overrides: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Pipe a JSON payload through a real hook script with an isolated environment."""
    env = {**clean_environ(also_drop=_AMBIENT), **env_overrides}
    return subprocess.run(
        [str(HOOKS / f"{stage}.py")],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        check=False,
        timeout=30,
    )


TITLE = "The X gotcha"


def _isolated_env(tmp_path: Path, proj: Path, *, vault: Path | None = None) -> dict[str, str]:
    # HOME is redirected because SessionMemoryConfig reads ~/.claude/sessionmemory.toml.
    # A developer who configures a vault root there would otherwise have every case
    # run against their real vault, registering pytest tmp dirs as projects in it.
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {
        "HOME": str(home),
        "XDG_STATE_HOME": str(tmp_path / "state"),
        "CLAUDE_PROJECT_DIR": str(proj),
        "SESSIONMEMORY_EMBEDDER": "stub",
    }
    if vault is not None:
        env[ROOT_ENV] = str(vault)
    return env


def _hooks_log(tmp_path: Path) -> str:
    """Everything the hooks wrote to the shared log under this test's XDG root."""
    return hooks_log_text(tmp_path / "state")


def _fake_vault(tmp_path: Path, proj: Path, *, title: str = TITLE) -> Path:
    """A real, initialized vault with `proj` registered and one learning page."""
    vault = tmp_path / "vault"
    initialize(vault)
    env = {**clean_environ(also_drop=_AMBIENT), ROOT_ENV: str(vault)}
    subprocess.run(
        [str(HOOKS.parent / "bin" / "sessionmemory"), "project", "register", "--cwd", str(proj)],
        env=env,
        check=True,
        capture_output=True,
    )
    field.new_page(
        vault / "projects" / proj.name / "learnings",
        title=title,
        summary="s",
        body="",
        now="2026-01-01T00:00:00Z",
    )
    return vault


def _store(tmp_path: Path, proj: Path) -> Store:
    """The Store a hook would resolve for `proj` under the tmp XDG roots."""
    return Store.for_cwd(
        cwd=proj,
        env={
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "CLAUDE_PROJECT_DIR": str(proj),
        },
    )


def _seed_handoff(tmp_path: Path, proj: Path, text: str = "# Handoff\nthe baton") -> Store:
    """Seed a HANDOFF.md into the project's machine-local state and return the store."""
    store = _store(tmp_path, proj)
    store.state_dir.mkdir(parents=True, exist_ok=True)
    store.handoff_path.write_text(text, encoding="utf-8")
    return store


# ---------------------------------------------------------------------------
# SessionStart
# ---------------------------------------------------------------------------


def test_sessionstart_empty_store_exits_cleanly(tmp_path: Path) -> None:
    """Verify SessionStart on an empty store exits 0 and leaves the store empty."""
    # Given an isolated, empty store
    proj = tmp_path / "proj"
    proj.mkdir()
    # When SessionStart runs
    proc = _run(
        "sessionstart", {"cwd": str(proj), "source": "startup"}, _isolated_env(tmp_path, proj)
    )
    # Then it exits cleanly and, with no transcript and no repository, records nothing
    assert proc.returncode == 0, proc.stderr
    assert not _store(tmp_path, proj).state_dir.exists()


def test_sessionstart_injects_the_block_the_vault_renders(tmp_path: Path) -> None:
    """Verify SessionStart returns whatever the vault CLI rendered, verbatim."""
    # Given a reachable vault with memory for this project
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    # When SessionStart runs
    payload = {"cwd": str(proj), "transcript_path": str(tmp_path / "t.jsonl"), "source": "startup"}
    proc = _run("sessionstart", payload, _isolated_env(tmp_path, proj, vault=vault))
    # Then the vault's block is the injected context
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert TITLE in context


def test_sessionstart_without_a_vault_injects_the_hint(tmp_path: Path) -> None:
    """Verify an unreachable vault is reported to the session, never an error at session start."""
    # Given no vault root anywhere
    proj = tmp_path / "proj"
    proj.mkdir()
    # When SessionStart runs
    proc = _run(
        "sessionstart", {"cwd": str(proj), "source": "startup"}, _isolated_env(tmp_path, proj)
    )
    # Then it exits cleanly and the hint is the whole injected context
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert context == sessionstart.NO_VAULT_HINT


def test_sessionstart_records_the_starting_commit(tmp_path: Path) -> None:
    """Verify the commit is captured at start; the sweep fires too late to read it."""
    # Given a project repository with one commit
    proj = tmp_path / "proj"
    proj.mkdir()
    git_env = clean_environ()
    for args in (["init", "-q"], ["config", "user.email", "t@e.com"], ["config", "user.name", "T"]):
        subprocess.run(["git", *args], cwd=proj, check=True, capture_output=True, env=git_env)
    (proj / "f.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True, env=git_env)
    subprocess.run(
        ["git", "commit", "-qm", "init"], cwd=proj, check=True, capture_output=True, env=git_env
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=proj,
        capture_output=True,
        text=True,
        check=True,
        env=git_env,
    ).stdout.strip()
    # When SessionStart runs
    _run("sessionstart", {"cwd": str(proj), "source": "startup"}, _isolated_env(tmp_path, proj))
    # Then the starting commit is on record for the sweep
    assert _store(tmp_path, proj).read_base_commit() == head


def _repo_with_two_commits(proj: Path) -> tuple[str, str]:
    """Initialize a repository with two commits and return both hashes, oldest first."""
    git_env = clean_environ()
    for args in (["init", "-q"], ["config", "user.email", "t@e.com"], ["config", "user.name", "T"]):
        subprocess.run(["git", *args], cwd=proj, check=True, capture_output=True, env=git_env)
    commits: list[str] = []
    for n in ("one", "two"):
        (proj / f"{n}.txt").write_text("x\n", encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=proj, check=True, capture_output=True, env=git_env)
        subprocess.run(
            ["git", "commit", "-qm", n], cwd=proj, check=True, capture_output=True, env=git_env
        )
        commits.append(
            subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=proj,
                capture_output=True,
                text=True,
                check=True,
                env=git_env,
            ).stdout.strip()
        )
    return commits[0], commits[1]


def test_repo_with_two_commits_ignores_a_leaked_git_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the tmp-repo builder targets its own project under a poisoned git env.

    A real `git commit` exports GIT_DIR (and often GIT_INDEX_FILE) into every
    subprocess its hooks spawn. If the builder forwarded that env to git
    unfiltered, `git add -A` in the tmp project would resolve against the
    outer repo's index instead of its own, staging the outer repo's tracked
    files as deleted.
    """
    # Given a decoy repo standing in for the outer repo running the hook
    decoy = tmp_path / "decoy"
    decoy.mkdir()
    git_env = clean_environ()
    for args in (["init", "-q"], ["config", "user.email", "t@e.com"], ["config", "user.name", "T"]):
        subprocess.run(["git", *args], cwd=decoy, check=True, capture_output=True, env=git_env)
    (decoy / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=decoy, check=True, capture_output=True, env=git_env)
    subprocess.run(
        ["git", "commit", "-qm", "test: decoy has a tracked file"],
        cwd=decoy,
        check=True,
        capture_output=True,
        env=git_env,
    )

    # When the tmp-repo builder runs with the outer repo's git env leaked in
    monkeypatch.setenv("GIT_DIR", str(decoy / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(decoy / ".git" / "index"))
    proj = tmp_path / "proj"
    proj.mkdir()
    first, second = _repo_with_two_commits(proj)

    # Then the decoy repo is untouched: its tracked file is not staged as deleted
    status = subprocess.run(
        ["git", "status", "--short"],
        cwd=decoy,
        capture_output=True,
        text=True,
        check=True,
        env=git_env,
    )
    assert status.stdout.strip() == ""
    # And the builder's own two commits landed in the tmp project, not the decoy
    assert first != second
    log = subprocess.run(
        ["git", "-C", str(proj), "log", "--oneline"],
        capture_output=True,
        text=True,
        check=True,
        env=git_env,
    )
    assert log.stdout.count("\n") == 2


@pytest.mark.parametrize("source", ["compact", "resume"])
def test_sessionstart_keeps_the_base_commit_on_a_continuation(source: str, tmp_path: Path) -> None:
    """Verify a compact or resume leaves the recorded start alone; the session is already logged."""
    # Given a session whose starting commit is on record and work committed since
    proj = tmp_path / "proj"
    proj.mkdir()
    first, second = _repo_with_two_commits(proj)
    store = _store(tmp_path, proj)
    store.state_dir.mkdir(parents=True, exist_ok=True)
    store.save_base_commit(first)
    # When SessionStart fires again for that same session
    proc = _run("sessionstart", {"cwd": str(proj), "source": source}, _isolated_env(tmp_path, proj))
    # Then the original start is kept, so the log still spans the whole session
    assert proc.returncode == 0, proc.stderr
    assert store.read_base_commit() == first
    assert store.read_base_commit() != second


def test_sessionstart_records_state_with_inject_disabled(tmp_path: Path) -> None:
    """Verify the sweep's state is captured even when memory injection is turned off."""
    # Given a project config turning inject off
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "sessionmemory.toml").write_text(
        "[inject]\nenabled = false\n", encoding="utf-8"
    )
    _repo_with_two_commits(proj)
    # When SessionStart runs
    payload = {"cwd": str(proj), "transcript_path": "/tmp/x/t.jsonl", "source": "startup"}  # noqa: S108
    proc = _run("sessionstart", payload, _isolated_env(tmp_path, proj))
    # Then the sweep still finds its transcript pointer and starting commit
    assert proc.returncode == 0, proc.stderr
    store = _store(tmp_path, proj)
    assert store.read_transcript_pointer() == "/tmp/x/t.jsonl"  # noqa: S108
    assert store.read_base_commit() != ""


def test_sessionstart_skips_state_when_the_sweep_is_disabled(tmp_path: Path) -> None:
    """Verify a disabled sweep records nothing; the state exists only to feed it."""
    # Given a project config turning the sweep off
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "sessionmemory.toml").write_text(
        "[sweep]\nenabled = false\n", encoding="utf-8"
    )
    # When SessionStart runs
    payload = {"cwd": str(proj), "transcript_path": "/tmp/x/t.jsonl", "source": "startup"}  # noqa: S108
    proc = _run("sessionstart", payload, _isolated_env(tmp_path, proj))
    # Then nothing was written for a sweep that will never run
    assert proc.returncode == 0, proc.stderr
    assert _store(tmp_path, proj).read_transcript_pointer() == ""


@pytest.mark.parametrize("sweeps_off", [False, True])
def test_sessionstart_shows_a_failed_sweep_once(tmp_path: Path, sweeps_off: bool) -> None:
    """Verify the next session is told a sweep failed, unless it was started without sweeps."""
    # Given a sweep that failed in an earlier session
    proj = tmp_path / "proj"
    proj.mkdir()
    FailedSweeps(_store(tmp_path, proj).state_dir).record(failed_sweep("lost-1", cwd=proj))
    env = _isolated_env(tmp_path, proj) | ({SWEEP_ENABLED_ENV: "false"} if sweeps_off else {})

    # When two sessions start
    payload = {"cwd": str(proj), "source": "startup"}
    first = _run("sessionstart", payload, env)
    second = _run("sessionstart", payload, env)

    # Then only the first is told
    assert first.returncode == 0, first.stderr
    assert ("Invalid API key" in first.stdout) is not sweeps_off
    assert "Invalid API key" not in second.stdout


def test_a_headless_session_does_not_use_up_the_failed_sweep_notice(tmp_path: Path) -> None:
    """Verify a `claude -p` run leaves the notice for a session a person reads."""
    # Given a sweep that failed in an earlier session
    proj = tmp_path / "proj"
    proj.mkdir()
    FailedSweeps(_store(tmp_path, proj).state_dir).record(failed_sweep("lost-1", cwd=proj))
    env = _isolated_env(tmp_path, proj)

    # When a `claude -p` run starts, then a person's session
    payload = {"cwd": str(proj), "source": "startup"}
    headless = _run("sessionstart", payload, env | {ENTRYPOINT_ENV: HEADLESS_ENTRYPOINT})
    interactive = _run("sessionstart", payload, env | {ENTRYPOINT_ENV: "cli"})

    # Then only the person's session is told
    assert "Invalid API key" not in headless.stdout
    assert "Invalid API key" in interactive.stdout


def test_sessionstart_saves_transcript_pointer(tmp_path: Path) -> None:
    """Verify SessionStart persists the transcript path to the state dir for the sweep."""
    # Given an isolated store and a transcript path on the event
    proj = tmp_path / "proj"
    proj.mkdir()
    # When SessionStart runs
    _run(
        "sessionstart",
        {"cwd": str(proj), "transcript_path": "/tmp/x/t.jsonl", "source": "startup"},  # noqa: S108
        _isolated_env(tmp_path, proj),
    )
    # Then the pointer file holds that path
    store = Store.for_cwd(
        cwd=proj, env={"XDG_STATE_HOME": str(tmp_path / "state"), "CLAUDE_PROJECT_DIR": str(proj)}
    )
    assert store.read_transcript_pointer() == "/tmp/x/t.jsonl"  # noqa: S108


def test_sessionstart_commits_the_vault(tmp_path: Path) -> None:
    """Verify a dirty vault is committed on session start."""
    # Given a registered vault holding one uncommitted page, under git
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    subprocess.run(["git", "init", "-q", "."], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.org"], cwd=vault, check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    env = _isolated_env(tmp_path, proj, vault=vault)
    # When SessionStart runs
    _run("sessionstart", {"cwd": str(proj), "source": "startup"}, env)
    # Then the outstanding page landed in a commit
    log = subprocess.run(
        ["git", "log", "--oneline"], cwd=vault, capture_output=True, text=True, check=True
    )
    assert "proj: add 1 learning" in log.stdout


def _git_vault(tmp_path: Path, proj: Path) -> Path:
    """A registered vault under git with one commit and one uncommitted learning."""
    vault = _fake_vault(tmp_path, proj)
    subprocess.run(["git", "init", "-q", "."], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.org"], cwd=vault, check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    return vault


@pytest.mark.parametrize("stage", ["sessionstart", "sessionend"])
def test_a_hook_skips_the_commit_while_another_projects_sweep_runs(
    stage: str, tmp_path: Path
) -> None:
    """Verify a vault commit waits for any project's sweep, since it stages the whole vault."""
    # Given a dirty vault and a sweep lock held by a different project on this machine
    proj = tmp_path / "proj"
    proj.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    vault = _git_vault(tmp_path, proj)
    held = Lock(_store(tmp_path, other).lock_path)
    assert held.acquire()
    env = _isolated_env(tmp_path, proj, vault=vault)
    try:
        # When this project's hook runs
        proc = _run(stage, {"cwd": str(proj), "source": "startup", "transcript_path": ""}, env)
    finally:
        held.release()
    # Then it skips the commit rather than staging the other sweep's unchecked writes
    assert proc.returncode == 0, proc.stderr
    assert "commit skipped: sweep in progress" in _hooks_log(tmp_path)
    log = subprocess.run(
        ["git", "log", "--oneline"], cwd=vault, capture_output=True, text=True, check=True
    )
    assert len(log.stdout.strip().splitlines()) == 1


def test_sessionstart_disabled_inject_exits_silently(tmp_path: Path) -> None:
    """Verify a config with inject disabled suppresses injection even on a seeded store."""
    # Given a seeded store and a project config turning inject off
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "sessionmemory.toml").write_text(
        "[inject]\nenabled = false\n", encoding="utf-8"
    )
    vault = _fake_vault(tmp_path, proj)
    # When SessionStart runs
    proc = _run(
        "sessionstart",
        {"cwd": str(proj), "source": "startup"},
        _isolated_env(tmp_path, proj, vault=vault),
    )
    # Then nothing is injected
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == ""


@pytest.fixture
def hook_payload(tmp_path: Path) -> dict:
    """A minimal startup payload for a fresh, non-git project directory."""
    proj = tmp_path / "proj"
    proj.mkdir()
    return {"cwd": str(proj), "source": "startup"}


@pytest.fixture
def registered_vault(tmp_path: Path, hook_payload: dict) -> Path:
    """A vault with the payload's project already registered."""
    return _fake_vault(tmp_path, Path(hook_payload["cwd"]))


@pytest.fixture
def unregistered_vault(tmp_path: Path, hook_payload: dict) -> Path:
    """An initialized vault that has never registered the payload's project."""
    root = tmp_path / "vault-root"
    initialize(root)
    return root


@pytest.fixture
def run_sessionstart(tmp_path: Path, request: pytest.FixtureRequest):
    """Run SessionStart against whichever vault fixture the test also requested."""

    def _run_it(payload: dict) -> dict:
        proj = Path(payload["cwd"])
        vault = None
        for name in ("registered_vault", "unregistered_vault"):
            if name in request.fixturenames:
                vault = request.getfixturevalue(name)
                break
        proc = _run("sessionstart", payload, _isolated_env(tmp_path, proj, vault=vault))
        assert proc.returncode == 0, proc.stderr
        return json.loads(proc.stdout)

    return _run_it


def _git_init(proj: Path, *, remote: str | None = None) -> None:
    """Turn `proj` into an empty git working tree, with `remote` as its origin when given.

    Only a repository with a remote is registered unattended, since the remote is what
    identifies it as the same project on every machine.
    """
    subprocess.run(
        ["git", "init", "-q"], cwd=proj, check=True, capture_output=True, env=clean_environ()
    )
    if remote is not None:
        subprocess.run(
            ["git", "remote", "add", "origin", remote],
            cwd=proj,
            check=True,
            capture_output=True,
            env=clean_environ(),
        )


def test_an_unregistered_repository_is_registered_at_session_start(
    unregistered_vault: Path, hook_payload: dict, run_sessionstart
) -> None:
    """Verify a git working tree the vault has never seen is registered before injection."""
    # Given an unregistered git repository with a remote and a reachable, initialized vault
    proj = Path(hook_payload["cwd"])
    _git_init(proj, remote=f"https://example.org/acme/{proj.name}.git")
    # When SessionStart runs
    output = run_sessionstart(hook_payload)
    # Then the vault holds the repository under its derived slug
    entry = registry.load(unregistered_vault)[proj.name]
    assert entry.root == str(proj.resolve())
    # And the session is told the slug, then given the guidance, never the hint
    context = output["hookSpecificOutput"]["additionalContext"]
    assert f"'{proj.name}'" in context
    assert "## Using this vault" in context
    assert "sessionmemory project register" not in context


def test_a_directory_outside_git_is_told_how_to_register(
    unregistered_vault: Path, hook_payload: dict, run_sessionstart
) -> None:
    """Verify a plain directory is never registered on its own, only told the command."""
    # Given an unregistered directory that is not a git working tree
    # (fixtures above)
    # When SessionStart runs
    output = run_sessionstart(hook_payload)
    # Then nothing was registered, and the injected context names the command that would
    assert registry.load(unregistered_vault) == {}
    assert "sessionmemory project register" in output["hookSpecificOutput"]["additionalContext"]


def test_a_repository_without_a_remote_is_told_how_to_register_or_connect(
    unregistered_vault: Path, hook_payload: dict, run_sessionstart
) -> None:
    """Verify a repository with no remote is never registered on its own.

    Without a remote nothing shows whether it is a project another machine registered
    under another folder name, so the session is told both commands instead.
    """
    # Given an unregistered git repository with no remote
    proj = Path(hook_payload["cwd"])
    _git_init(proj)
    # When SessionStart runs
    output = run_sessionstart(hook_payload)
    # Then nothing was registered, and the hint names registering and connecting
    assert registry.load(unregistered_vault) == {}
    context = output["hookSpecificOutput"]["additionalContext"]
    assert "sessionmemory project register --slug" in context


def test_a_registration_the_cli_refuses_falls_back_to_the_hint(
    unregistered_vault: Path, hook_payload: dict, run_sessionstart, tmp_path: Path
) -> None:
    """Verify a refused registration leaves the person the command, not a silent start."""
    # Given a repository whose derived slug is already taken by another root
    proj = Path(hook_payload["cwd"])
    _git_init(proj, remote=f"https://example.org/acme/{proj.name}.git")
    taken = tmp_path / "elsewhere"
    taken.mkdir()
    subprocess.run(
        [
            str(HOOKS.parent / "bin" / "sessionmemory"),
            "project",
            "register",
            "--cwd",
            str(taken),
            "--slug",
            proj.name,
        ],
        env={**clean_environ(also_drop=_AMBIENT), ROOT_ENV: str(unregistered_vault)},
        check=True,
        capture_output=True,
    )
    # When SessionStart runs
    output = run_sessionstart(hook_payload)
    # Then the registry is unchanged and the hint is injected
    assert registry.load(unregistered_vault)[proj.name].root == str(taken.resolve())
    assert "sessionmemory project register" in output["hookSpecificOutput"]["additionalContext"]


def test_a_registered_project_gets_no_hint(
    registered_vault: Path, hook_payload: dict, run_sessionstart
) -> None:
    """Verify a registered project's memory block never carries the registration hint."""
    # Given a project already registered with the vault
    # (fixtures above)
    # When SessionStart runs
    output = run_sessionstart(hook_payload)
    # Then no registration hint is present
    assert "sessionmemory project register" not in output["hookSpecificOutput"]["additionalContext"]


def _write_exclude(tmp_path: Path, *entries: str) -> None:
    """Write the exclude list to the config file under the hooks' isolated HOME."""
    path = tmp_path / "home" / ".claude" / "sessionmemory.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"[projects]\nexclude = {json.dumps(entries)}\n", encoding="utf-8")


def _vault_files(vault: Path) -> dict[str, bytes]:
    """Every file in the vault with its content, leaving out the registry's lock file."""
    return {
        str(path.relative_to(vault)): path.read_bytes()
        for path in vault.rglob("*")
        if path.is_file() and path.suffix != ".lock"
    }


def test_an_excluded_repository_is_left_alone(
    unregistered_vault: Path, hook_payload: dict, run_sessionstart, tmp_path: Path
) -> None:
    """Verify an excluded repository is never registered and still receives its handoff."""
    # Given a repository the hook would register, excluded, with a handoff waiting
    proj = Path(hook_payload["cwd"])
    _git_init(proj, remote="https://example.org/acme/proj.git")
    _write_exclude(tmp_path, str(proj))
    _seed_handoff(tmp_path, proj, "the baton")
    # When SessionStart runs
    output = run_sessionstart(hook_payload)
    # Then the handoff is the whole context and the vault holds no project
    assert output["hookSpecificOutput"]["additionalContext"] == "the baton"
    assert registry.load(unregistered_vault) == {}
    assert "excluded" in _hooks_log(tmp_path)


@pytest.mark.parametrize("inject", [True, False])
def test_an_excluded_registered_project_gets_no_memory_or_links(
    tmp_path: Path, inject: bool
) -> None:
    """Verify exclusion stops memory and local links whatever the inject setting says."""
    # Given a registered project with a local entry in the vault, excluded afterwards
    proj, vault = _local_repo(tmp_path)
    _write_exclude(tmp_path, str(proj))
    (proj / ".claude").mkdir()
    (proj / ".claude" / "sessionmemory.toml").write_text(
        f"[inject]\nenabled = {str(inject).lower()}\n", encoding="utf-8"
    )
    before = _vault_files(vault)
    # When a session starts / Then it is told nothing, and neither side changes
    assert _start(tmp_path, proj, vault) == ""
    assert not (proj / "CLAUDE.local.md").is_symlink()
    assert _vault_files(vault) == before


def test_a_session_that_left_an_excluded_folder_gets_no_memory_or_links(tmp_path: Path) -> None:
    """Verify a compaction in a subfolder keeps the exclusion of the folder it was opened in."""
    # Given a registered folder outside git, excluded, with a local entry in the vault
    proj = tmp_path / "proj"
    (proj / "sub").mkdir(parents=True)
    vault = _fake_vault(tmp_path, proj)
    local = vault / "projects" / proj.name / "local"
    local.mkdir(parents=True, exist_ok=True)
    (local / "CLAUDE.local.md").write_text("CANARY-LOCAL", encoding="utf-8")
    _write_exclude(tmp_path, str(proj))
    # When the session moves to a subfolder and is compacted there
    payload = {"cwd": str(proj / "sub"), "source": "compact"}
    proc = _run("sessionstart", payload, _isolated_env(tmp_path, proj, vault=vault))
    # Then it is told nothing and nothing is linked
    assert (proc.returncode, proc.stdout.strip()) == (0, "")
    assert not (proj / "CLAUDE.local.md").is_symlink()


@pytest.mark.parametrize("exclude", [True, False])
def test_session_start_remembers_only_an_excluded_session(tmp_path: Path, exclude: bool) -> None:
    """Verify the sweep can tell a session was excluded after its folder is deleted."""
    proj, vault = _local_repo(tmp_path)
    if exclude:
        _write_exclude(tmp_path, str(proj))
    env = _isolated_env(tmp_path, proj, vault=vault)
    payload = {"cwd": str(proj), "source": "startup", "session_id": "session-1"}
    assert _run("sessionstart", payload, env).returncode == 0
    assert excluded_sessions.is_recorded("session-1", env=env) is exclude


def test_an_excluded_folder_hides_the_failed_sweep_notice(tmp_path: Path) -> None:
    """Verify a failure is kept unannounced, so it shows if the folder is included again."""
    proj, vault = _local_repo(tmp_path)
    _write_exclude(tmp_path, str(proj))
    failures = FailedSweeps(_store(tmp_path, proj).state_dir)
    failures.record(failed_sweep("lost-1", cwd=proj))
    assert _start(tmp_path, proj, vault) == ""
    assert [failure.session_id for failure in failures.unannounced()] == ["lost-1"]


def test_an_invalid_exclude_list_registers_nothing_and_says_why(
    unregistered_vault: Path, hook_payload: dict, run_sessionstart, tmp_path: Path
) -> None:
    """Verify a faulty list stops registration and names the entry to correct."""
    _git_init(Path(hook_payload["cwd"]), remote="https://example.org/acme/proj.git")
    _write_exclude(tmp_path, "relative")
    context = run_sessionstart(hook_payload)["hookSpecificOutput"]["additionalContext"]
    assert "'relative'" in context
    assert "project register" not in context
    assert registry.load(unregistered_vault) == {}


def _fake_vault_cli(
    *,
    memory: str,
    resolution: dict | None,
    registers_as: str | None = None,
) -> type:
    """A VaultCLI stand-in whose resolve, register, and inject outcomes are fixed.

    The real vault always renders something once a project is registered, so
    it cannot exercise the branches where inject comes back empty on a
    registered project, or where the CLI cannot answer at all. This fake
    decouples the three so each branch in `_memory_block` gets a direct test.
    """

    class _FakeVaultCLI:
        cli = Path("/fake/bin/sessionmemory")
        command = str(cli)
        registered_cwds: ClassVar[list[Path]] = []

        @classmethod
        def discover(
            cls,
            *,
            env: dict,  # noqa: ARG003
            configured: str | None = None,  # noqa: ARG003
        ) -> _FakeVaultCLI:
            return cls()

        def resolve(self, *, cwd: Path, env: dict) -> dict | None:
            return resolution

        def register(self, *, cwd: Path, env: dict) -> str | None:
            self.registered_cwds.append(cwd)
            return registers_as

        def inject(self, *, cwd: Path, env: dict) -> str:
            return memory

    return _FakeVaultCLI


def _build_memory_block(cfg: SessionMemoryConfig, *, cwd: Path) -> str | None:
    """Build the memory block from what the current `VaultCLI` finds, as a session start does."""
    vault = sessionstart.VaultCLI.discover(env=os.environ, configured=cfg.vault_root)
    resolution = vault.resolve(cwd=cwd, env=os.environ) if vault else None
    return sessionstart._memory_block(cfg, cwd=cwd, vault=vault, resolution=resolution)


def test_an_unresolved_folder_links_no_local_entries(tmp_path: Path, mocker) -> None:
    """Verify nothing is linked while the CLI cannot say whether the folder is excluded."""
    vault = mocker.create_autospec(sessionstart.VaultCLI, instance=True, command="sessionmemory")
    sessionstart._memory_and_local_blocks(
        SessionMemoryConfig(),
        cwd=tmp_path,
        vault=vault,
        resolution=None,
        clauses=[],
        log=logging.getLogger("test"),
    )
    vault.sync_local.assert_not_called()


def test_memory_block_none_when_inject_is_disabled(tmp_path: Path) -> None:
    """Verify a disabled inject config short-circuits before any vault is discovered."""
    # Given inject disabled
    cfg = SessionMemoryConfig(inject_enabled=False)
    # When the memory block is built
    result = _build_memory_block(cfg, cwd=tmp_path)
    # Then there is nothing to say
    assert result is None


def test_memory_block_hints_when_no_vault_is_discovered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify no vault reachable yields a hint naming both ways to configure one."""
    # Given a VaultCLI.discover that finds nothing
    monkeypatch.setattr(sessionstart.VaultCLI, "discover", classmethod(lambda cls, **_kwargs: None))
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then the session is told nothing will be recorded and how to point the hooks at a vault
    assert result == sessionstart.NO_VAULT_HINT
    assert "SESSIONMEMORY_VAULT" in result
    assert "[vault]" in result
    assert "~/.claude/sessionmemory.toml" in result


def test_memory_block_none_when_inject_is_off_and_no_vault_is_discovered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify the no-vault hint follows the inject toggle like every other block."""
    # Given injection turned off and no vault reachable
    monkeypatch.setattr(sessionstart.VaultCLI, "discover", classmethod(lambda cls, **_kwargs: None))
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(inject_enabled=False), cwd=tmp_path)
    # Then there is nothing to say
    assert result is None


def test_memory_block_omits_the_hint_for_a_registered_project_with_nothing_to_say(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify a registered project whose inject comes back empty gets no hint."""
    # Given a vault that reports the project registered but has nothing to inject
    fake_cli = _fake_vault_cli(memory="", resolution={"registered": True, "repo_root": "/r"})
    monkeypatch.setattr(sessionstart, "VaultCLI", fake_cli)
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then there is nothing to say, not a wrongful registration hint
    assert result is None
    assert fake_cli.registered_cwds == []


def test_memory_block_hints_for_an_unregistered_directory_outside_git(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify a plain directory is told the command rather than registered."""
    # Given a vault that reports the directory unregistered and outside any repository
    fake_cli = _fake_vault_cli(memory="", resolution={"registered": False, "repo_root": None})
    monkeypatch.setattr(sessionstart, "VaultCLI", fake_cli)
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then the registration hint names the absolute CLI path, not a bare `sessionmemory`
    # that a plugin-only install has nowhere on PATH to resolve, and nothing was registered
    assert result == sessionstart._unregistered_hint(fake_cli())
    assert str(fake_cli.cli) in result
    assert fake_cli.registered_cwds == []


def test_memory_block_hints_when_the_cli_cannot_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify an unreadable `project` answer is treated as unregistered, never as a repository."""
    # Given a vault whose CLI could not resolve the directory at all
    fake_cli = _fake_vault_cli(memory="", resolution=None)
    monkeypatch.setattr(sessionstart, "VaultCLI", fake_cli)
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then the hint is given and no registration was attempted
    assert result == sessionstart._unregistered_hint(fake_cli())
    assert fake_cli.registered_cwds == []


def test_memory_block_registers_a_repository_and_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify an unregistered repository is registered for `cwd` and the slug is reported."""
    # Given a vault that reports an unregistered git working tree
    fake_cli = _fake_vault_cli(
        memory="## Guides",
        resolution={"registered": False, "repo_root": "/r", "remotes": ["example.org/acme/r"]},
        registers_as="r",
    )
    monkeypatch.setattr(sessionstart, "VaultCLI", fake_cli)
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then the directory was registered, and the block leads with the slug before the memory
    assert fake_cli.registered_cwds == [tmp_path]
    assert result is not None
    assert result.index("'r'") < result.index("## Guides")
    assert result.endswith(sessionstart.SKILL_POINTER)


def test_memory_block_reports_a_registration_even_when_inject_is_empty(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify the registration is reported on its own when the vault renders nothing after it."""
    # Given a registration that succeeds and an inject that comes back empty
    fake_cli = _fake_vault_cli(
        memory="",
        resolution={"registered": False, "repo_root": "/r", "remotes": ["example.org/acme/r"]},
        registers_as="r",
    )
    monkeypatch.setattr(sessionstart, "VaultCLI", fake_cli)
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then the block is the registration line alone
    assert result == sessionstart._registered_note("r")


def test_memory_block_hints_when_registration_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify a refused registration falls back to naming the command."""
    # Given a repository the CLI refuses to register
    fake_cli = _fake_vault_cli(
        memory="", resolution={"registered": False, "repo_root": "/r"}, registers_as=None
    )
    monkeypatch.setattr(sessionstart, "VaultCLI", fake_cli)
    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)
    # Then the hint is the whole answer
    assert result == sessionstart._unregistered_hint(fake_cli())


# ---------------------------------------------------------------------------
# SessionStart - handoff consumption
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", ["compact", "clear", "startup"])
def test_sessionstart_consumes_handoff_on_fresh_start(source: str, tmp_path: Path) -> None:
    """Verify a handoff is injected and then deleted on compact/clear/startup."""
    # Given a project with a pending handoff
    proj = tmp_path / "proj"
    proj.mkdir()
    store = _seed_handoff(tmp_path, proj)
    # When SessionStart runs from a fresh-context source
    proc = _run("sessionstart", {"cwd": str(proj), "source": source}, _isolated_env(tmp_path, proj))
    # Then the baton is injected and the file is consumed
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "the baton" in context
    assert not store.handoff_path.exists()


def test_sessionstart_consumes_handoff_on_unknown_source(tmp_path: Path) -> None:
    """Verify any non-resume source consumes the handoff (denylist, not allowlist)."""
    # Given a pending handoff and a source string the hook does not enumerate
    proj = tmp_path / "proj"
    proj.mkdir()
    store = _seed_handoff(tmp_path, proj)
    # When SessionStart runs from an unknown future start source
    proc = _run(
        "sessionstart",
        {"cwd": str(proj), "source": "some-new-source"},
        _isolated_env(tmp_path, proj),
    )
    # Then the baton is still injected and consumed rather than stranded
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "the baton" in context
    assert not store.handoff_path.exists()


def test_sessionstart_skips_handoff_on_resume(tmp_path: Path) -> None:
    """Verify resume neither injects nor deletes the handoff (same session may own it)."""
    # Given a project with a pending handoff
    proj = tmp_path / "proj"
    proj.mkdir()
    store = _seed_handoff(tmp_path, proj)
    # When SessionStart runs from a resume
    proc = _run(
        "sessionstart", {"cwd": str(proj), "source": "resume"}, _isolated_env(tmp_path, proj)
    )
    # Then the handoff is neither injected nor consumed
    assert proc.returncode == 0, proc.stderr
    assert "the baton" not in proc.stdout
    assert store.handoff_path.exists()


def test_sessionstart_consumes_handoff_when_inject_disabled(tmp_path: Path) -> None:
    """Verify the handoff is carried even when memory injection is disabled."""
    # Given a pending handoff and a project config turning inject off
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "sessionmemory.toml").write_text(
        "[inject]\nenabled = false\n", encoding="utf-8"
    )
    store = _seed_handoff(tmp_path, proj)
    # When SessionStart runs
    proc = _run(
        "sessionstart", {"cwd": str(proj), "source": "startup"}, _isolated_env(tmp_path, proj)
    )
    # Then the explicit user artifact is still injected and consumed
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "the baton" in context
    assert not store.handoff_path.exists()


def test_sessionstart_handoff_precedes_memory(tmp_path: Path) -> None:
    """Verify the handoff block is emitted ahead of the memory block."""
    # Given a project with both a handoff and vault memory
    proj = tmp_path / "proj"
    proj.mkdir()
    _seed_handoff(tmp_path, proj)
    vault = _fake_vault(tmp_path, proj)
    # When SessionStart runs
    proc = _run(
        "sessionstart",
        {"cwd": str(proj), "source": "startup"},
        _isolated_env(tmp_path, proj, vault=vault),
    )
    # Then both appear, handoff first
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert context.index("the baton") < context.index(TITLE)


def test_sessionstart_keeps_handoff_when_emit_fails(tmp_path: Path) -> None:
    """Verify a failed inject leaves the handoff in place (delete only after a clean emit)."""
    # Given a pending handoff and a stdout that cannot be written (read end of a pipe)
    proj = tmp_path / "proj"
    proj.mkdir()
    store = _seed_handoff(tmp_path, proj)
    read_fd, write_fd = os.pipe()
    base = clean_environ(also_drop=_AMBIENT)
    try:
        # When SessionStart tries to emit to an unwritable fd, the flush raises
        proc = subprocess.run(
            [str(HOOKS / "sessionstart.py")],
            input=json.dumps({"cwd": str(proj), "source": "startup"}),
            stdout=read_fd,  # read end is not writable -> os.write fails with EBADF
            stderr=subprocess.PIPE,
            text=True,
            env={**base, **_isolated_env(tmp_path, proj)},
            check=False,
            timeout=30,
        )
    finally:
        os.close(read_fd)
        os.close(write_fd)
    # Then the hook still fails open (exit 0) and the baton survives for a retry
    assert proc.returncode == 0, proc.stderr
    assert store.handoff_path.exists()


def test_sessionstart_logs_one_started_line(tmp_path: Path) -> None:
    """Verify a start with a vault writes one line naming the source, the CLI, the commit, and the inject."""
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    env = _isolated_env(tmp_path, proj, vault=vault)
    proc = _run(
        "sessionstart",
        {"cwd": str(proj), "source": "startup", "session_id": "abcdef12-0000"},
        env,
    )
    assert proc.returncode == 0, proc.stderr
    (line,) = [x for x in _hooks_log(tmp_path).splitlines() if "started (" in x]
    assert "INFO  [sessionstart] proj: started (" in line
    assert line.endswith(") (session=abcdef12)")
    assert "source startup" in line
    assert "commit skipped: not a repository" in line
    assert "memory injected" in line


def test_sessionstart_logs_the_no_vault_case(tmp_path: Path) -> None:
    """Verify a start that found no vault says so in its line."""
    proj = tmp_path / "proj"
    proj.mkdir()
    proc = _run(
        "sessionstart", {"cwd": str(proj), "source": "startup"}, _isolated_env(tmp_path, proj)
    )
    assert proc.returncode == 0, proc.stderr
    assert (
        "proj: started (source startup, no vault, commit skipped: no vault, "
        "no memory: no vault) (session=-)" in _hooks_log(tmp_path)
    )


# ---------------------------------------------------------------------------
# SessionEnd (sweep) - never spawns a real worker
# ---------------------------------------------------------------------------


def test_sweep_headless_guard_short_circuits(tmp_path: Path) -> None:
    """Verify the headless guard makes the sweep scripts exit 0 silently with no side effects."""
    # Given the headless guard set
    proj = tmp_path / "proj"
    proj.mkdir()
    env = {**_isolated_env(tmp_path, proj), "SESSIONMEMORY_HEADLESS": "1"}
    # When the sweep script runs
    proc = _run("sessionend", {"cwd": str(proj)}, env)
    # Then it exits cleanly, emits nothing, and the hooks log stays empty
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == ""
    assert _hooks_log(tmp_path) == ""


def test_sweep_below_threshold_does_not_spawn(tmp_path: Path) -> None:
    """Verify a below-threshold transcript exits 0 without spawning a worker."""
    # Given no transcript (0 meaningful exchanges), no vault, and no headless guard
    proj = tmp_path / "proj"
    proj.mkdir()
    # When the sweep script runs
    proc = _run(
        "sessionend", {"cwd": str(proj), "transcript_path": ""}, _isolated_env(tmp_path, proj)
    )
    # Then it exits cleanly and the hooks log names why nothing ran
    assert proc.returncode == 0, proc.stderr
    assert "sweep skipped: no vault" in _hooks_log(tmp_path)


def test_sweep_disabled_exits_without_gating(tmp_path: Path) -> None:
    """Verify a config with sweep disabled exits 0 before any gating."""
    # Given a project config turning the sweep off
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "sessionmemory.toml").write_text(
        "[sweep]\nenabled = false\n", encoding="utf-8"
    )
    # When the sweep script runs
    proc = _run(
        "sessionend", {"cwd": str(proj), "transcript_path": ""}, _isolated_env(tmp_path, proj)
    )
    # Then it exits cleanly with no side effects
    assert proc.returncode == 0, proc.stderr
    assert "sweep skipped: disabled" in _hooks_log(tmp_path)


def test_sessionend_commits_the_vault(tmp_path: Path) -> None:
    """Verify a dirty vault is committed on session end, even when no sweep fires."""
    # Given a registered vault holding one uncommitted page, under git
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    subprocess.run(["git", "init", "-q", "."], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.org"], cwd=vault, check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    env = _isolated_env(tmp_path, proj, vault=vault)
    # When SessionEnd runs with a below-threshold transcript, so no sweep spawns
    proc = _run("sessionend", {"cwd": str(proj), "transcript_path": ""}, env)
    # Then the outstanding page still landed in a commit
    assert proc.returncode == 0, proc.stderr
    assert "sweep skipped: no transcript" in _hooks_log(tmp_path)
    assert re.search(
        r"\[sessionend  \] proj: committed [0-9a-f]{7} \(session=-\)", _hooks_log(tmp_path)
    )
    log = subprocess.run(
        ["git", "log", "--oneline"], cwd=vault, capture_output=True, text=True, check=True
    )
    assert "proj: add 1 learning" in log.stdout


def test_sessionend_commits_when_the_sweep_is_disabled(tmp_path: Path) -> None:
    """Verify the checkpoint still lands when the sweep itself is turned off."""
    # Given a registered vault holding one uncommitted page, under git, with the
    # sweep disabled for this project
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    subprocess.run(["git", "init", "-q", "."], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.org"], cwd=vault, check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "sessionmemory.toml").write_text(
        "[sweep]\nenabled = false\n", encoding="utf-8"
    )
    env = _isolated_env(tmp_path, proj, vault=vault)
    # When SessionEnd runs with the sweep disabled
    proc = _run("sessionend", {"cwd": str(proj), "transcript_path": ""}, env)
    # Then no sweep ran, but the outstanding page still landed in a commit
    assert proc.returncode == 0, proc.stderr
    assert "sweep skipped: disabled" in _hooks_log(tmp_path)
    log = subprocess.run(
        ["git", "log", "--oneline"], cwd=vault, capture_output=True, text=True, check=True
    )
    assert "proj: add 1 learning" in log.stdout


def test_sessionend_never_starts_the_vault_cli(tmp_path: Path) -> None:
    """Verify SessionEnd commits without a version handshake eating Claude Code's budget."""
    # Given a registered vault under git, and a `sessionmemory` on PATH that
    # records every run
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    subprocess.run(["git", "init", "-q", "."], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.org"], cwd=vault, check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault, check=True, capture_output=True)
    bindir = tmp_path / "pathbin"
    bindir.mkdir()
    sentinel = tmp_path / "cli-ran"
    spy = bindir / "sessionmemory"
    spy.write_text(f"#!/bin/sh\ntouch {sentinel}\necho 99.0.0\n", encoding="utf-8")
    spy.chmod(0o755)
    env = _isolated_env(tmp_path, proj, vault=vault)
    env["PATH"] = os.pathsep.join([str(bindir), os.environ["PATH"]])
    # When SessionEnd runs with a below-threshold transcript
    proc = _run("sessionend", {"cwd": str(proj), "transcript_path": ""}, env)
    # Then the vault is committed and the CLI never ran
    assert proc.returncode == 0, proc.stderr
    assert re.search(r"\[sessionend  \] proj: committed [0-9a-f]{7}", _hooks_log(tmp_path))
    assert not sentinel.exists()


def test_sessionend_skips_the_commit_while_a_sweep_worker_holds_the_lock(
    tmp_path: Path,
) -> None:
    """Verify SessionEnd defers to a sweep worker still writing rather than racing it."""
    # Given a registered vault holding one uncommitted page, under git, and a
    # sweep-worker lock held for this project
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _fake_vault(tmp_path, proj)
    subprocess.run(["git", "init", "-q", "."], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "t@example.org"], cwd=vault, check=True, capture_output=True
    )
    subprocess.run(["git", "config", "user.name", "t"], cwd=vault, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-q", "--allow-empty", "-m", "init"],
        cwd=vault,
        check=True,
        capture_output=True,
    )
    store = _store(tmp_path, proj)
    held = Lock(store.lock_path)
    assert held.acquire()
    env = _isolated_env(tmp_path, proj, vault=vault)
    try:
        # When SessionEnd runs with a below-threshold transcript, so no sweep spawns
        proc = _run("sessionend", {"cwd": str(proj), "transcript_path": ""}, env)
    finally:
        held.release()
    # Then the commit is skipped, leaving only the vault's initial commit
    assert proc.returncode == 0, proc.stderr
    assert "commit skipped: sweep in progress" in _hooks_log(tmp_path)
    log = subprocess.run(
        ["git", "log", "--oneline"], cwd=vault, capture_output=True, text=True, check=True
    )
    assert len(log.stdout.strip().splitlines()) == 1


def test_a_hook_with_a_bad_transcript_path_still_exits_zero_and_logs(tmp_path: Path) -> None:
    """Verify a transcript pointer that cannot be read is gated away rather than crashing."""
    proj = tmp_path / "proj"
    proj.mkdir()
    env = _isolated_env(tmp_path, proj)
    # A transcript pointer naming a directory makes `read_entries` swallow an
    # OSError and return [], so the gate sees an empty window and declines.
    proc = _run(
        "sessionend",
        {"cwd": str(proj), "transcript_path": str(tmp_path), "session_id": "crash-1"},
        env,
    )
    assert proc.returncode == 0, proc.stderr
    text = _hooks_log(tmp_path)
    assert "(session=crash-1)" in text
    assert "sweep skipped" in text


@pytest.mark.parametrize("hook", [sessionstart, sessionend])
def test_a_crash_inside_a_hook_reaches_the_log_with_its_traceback(
    hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify fail-open no longer means silent: the exception and its traceback are on record."""
    proj = tmp_path / "proj"
    proj.mkdir()
    for key, value in _isolated_env(tmp_path, proj).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(hook, "read_payload", lambda: {"cwd": str(proj), "session_id": "crash-42"})

    def _explode(*args: object, **kwargs: object) -> None:
        message = "kaboom"
        raise RuntimeError(message)

    monkeypatch.setattr(hook, "_run", _explode)
    hook.main()  # must not raise
    text = _hooks_log(tmp_path)
    assert "proj: hook failed (session=crash-42)" in text
    assert "Traceback" in text
    assert "RuntimeError: kaboom" in text


@pytest.mark.parametrize("hook", [sessionstart, sessionend])
def test_begin_raising_still_returns_from_main_without_raising(
    hook: ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a hook survives even a crash before the log is configured."""
    proj = tmp_path / "proj"
    proj.mkdir()
    for key, value in _isolated_env(tmp_path, proj).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(hook, "read_payload", lambda: {"cwd": str(proj)})

    def _explode(*args: object, **kwargs: object) -> None:
        message = "no context yet"
        raise RuntimeError(message)

    monkeypatch.setattr(hook, "begin", _explode)
    hook.main()  # must not raise


def test_memory_block_names_the_skill_that_carries_the_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify a session with memory is also told where the full command surface is."""
    # Given a vault with something to inject
    monkeypatch.setattr(
        sessionstart,
        "VaultCLI",
        _fake_vault_cli(memory="## Guides", resolution={"registered": True}),
    )

    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)

    # Then the block carries the vault's own text and the pointer this layer adds
    assert result is not None
    assert result.startswith("## Guides")
    assert "cli" in result


def test_memory_block_omits_the_skill_pointer_when_there_is_no_memory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify the guide pointer never rides along with the registration hint.

    `SKILL_POINTER` is added only once a project actually has memory to point at;
    an unregistered project has nothing for it to describe, so it must not appear
    alongside the registration hint.
    """
    # Given an unregistered project, whose one useful instruction is how to register
    monkeypatch.setattr(
        sessionstart,
        "VaultCLI",
        _fake_vault_cli(memory="", resolution={"registered": False, "repo_root": None}),
    )

    # When the memory block is built
    result = _build_memory_block(SessionMemoryConfig(), cwd=tmp_path)

    # Then it names registering and nothing else
    assert result is not None
    assert "register" in result
    assert sessionstart.SKILL_POINTER not in result


# ---------------------------------------------------------------------------
# _write_all / _record_session_state (module-private, exercised directly)
# ---------------------------------------------------------------------------


def test_write_all_writes_the_whole_payload_across_short_writes(tmp_path: Path) -> None:
    """Verify a payload larger than one os.write can accept is written in full.

    A background thread drains the pipe concurrently, since a write larger
    than the pipe's buffer would otherwise block `_write_all` forever waiting
    for a reader that only starts once the write returns.
    """
    # Given a pipe and a payload larger than its buffer, with a background
    # thread draining the read end concurrently
    read_fd, write_fd = os.pipe()
    payload = b"x" * 5_000_000  # comfortably larger than a pipe's buffer
    received = bytearray()

    def _drain() -> None:
        while chunk := os.read(read_fd, 65536):
            received.extend(chunk)

    reader = threading.Thread(target=_drain)
    reader.start()

    # When writing the whole payload
    try:
        sessionstart._write_all(write_fd, payload)
    finally:
        os.close(write_fd)
    reader.join(timeout=10)
    os.close(read_fd)

    # Then every byte arrived on the other end
    assert not reader.is_alive()
    assert bytes(received) == payload


def test_record_session_state_saves_the_transcript_pointer(tmp_path: Path) -> None:
    """Verify a fresh session's transcript path is recorded for the sweep to find."""
    # Given a store and a payload carrying a transcript path
    store = Store(key="k", state_dir=tmp_path / "state")
    payload = {"transcript_path": "/tmp/x/session.jsonl", "source": "startup"}  # noqa: S108

    # When recording the session state
    sessionstart._record_session_state(store, payload=payload, cwd=tmp_path)

    # Then the transcript path is saved for the sweep to find
    assert store.read_transcript_pointer() == "/tmp/x/session.jsonl"  # noqa: S108


def test_record_session_state_records_the_base_commit_on_a_fresh_start(tmp_path: Path) -> None:
    """Verify a non-continuation start records HEAD as the session's starting commit."""
    # Given a repo with a commit, and a payload whose source is not a continuation
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "--allow-empty", "-qm", "x"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    store = Store(key="k", state_dir=tmp_path / "state")

    # When recording the session state
    sessionstart._record_session_state(store, payload={"source": "startup"}, cwd=tmp_path)

    # Then the starting commit is recorded
    assert store.read_base_commit() != ""


def test_record_session_state_skips_the_base_commit_on_a_continuation(tmp_path: Path) -> None:
    """Verify a resumed session never overwrites the commit the original start recorded."""
    # Given a repo with a commit and a store already recording an earlier base commit
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "--allow-empty", "-qm", "x"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    store = Store(key="k", state_dir=tmp_path / "state")
    store.save_base_commit("original-commit")

    # When recording session state for a "resume" source
    sessionstart._record_session_state(store, payload={"source": "resume"}, cwd=tmp_path)

    # Then the original base commit is left untouched
    assert store.read_base_commit() == "original-commit"


def _local_repo(tmp_path: Path, canary: str = "CANARY-LOCAL") -> tuple[Path, Path]:
    """A git work tree registered in a vault that holds a CLAUDE.local.md copy."""
    proj = tmp_path / "proj"
    proj.mkdir()
    git_env = clean_environ()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@example.org"],
        ["config", "user.name", "t"],
        ["commit", "-q", "--allow-empty", "-m", "init"],
    ):
        subprocess.run(["git", *args], cwd=proj, check=True, capture_output=True, env=git_env)
    vault = _fake_vault(tmp_path, proj)
    (vault / "projects" / proj.name / "local").mkdir(parents=True, exist_ok=True)
    (vault / "projects" / proj.name / "local" / "CLAUDE.local.md").write_text(
        canary, encoding="utf-8"
    )
    return proj, vault


def _start(tmp_path: Path, proj: Path, vault: Path) -> str:
    payload = {"cwd": str(proj), "source": "startup"}
    proc = _run("sessionstart", payload, _isolated_env(tmp_path, proj, vault=vault))
    assert proc.returncode == 0, proc.stderr
    if not proc.stdout.strip():
        return ""
    return json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]


def test_sessionstart_links_and_injects_local_md_once(tmp_path: Path) -> None:
    """Verify the first start links the vault copy and injects it, and a later start does not."""
    # Given a registered git project whose vault holds a CLAUDE.local.md
    proj, vault = _local_repo(tmp_path)
    # When the first session starts
    context = _start(tmp_path, proj, vault)
    # Then the checkout links to the vault copy and the session is given its content
    assert (proj / "CLAUDE.local.md").is_symlink()
    assert "CANARY-LOCAL" in context
    assert "did not load it for this session" in context
    # And a second start leaves the content to Claude Code
    assert "CANARY-LOCAL" not in _start(tmp_path, proj, vault)


def test_sessionstart_leaves_a_regular_local_md_alone(tmp_path: Path) -> None:
    """Verify a regular CLAUDE.local.md in the checkout is never replaced."""
    proj, vault = _local_repo(tmp_path)
    (proj / "CLAUDE.local.md").write_text("mine", encoding="utf-8")
    context = _start(tmp_path, proj, vault)
    assert not (proj / "CLAUDE.local.md").is_symlink()
    assert (proj / "CLAUDE.local.md").read_text(encoding="utf-8") == "mine"
    assert "CANARY-LOCAL" not in context


def test_sessionstart_local_link_disabled(tmp_path: Path) -> None:
    """Verify `[local] link = false` stops the link."""
    proj, vault = _local_repo(tmp_path)
    (tmp_path / "home" / ".claude").mkdir(parents=True, exist_ok=True)
    (tmp_path / "home" / ".claude" / "sessionmemory.toml").write_text("[local]\nlink = false\n")
    _start(tmp_path, proj, vault)
    assert not (proj / "CLAUDE.local.md").exists()
    assert not (proj / "CLAUDE.local.md").is_symlink()


def test_sessionstart_logs_a_local_conflict(tmp_path: Path) -> None:
    """Verify a regular file beside a vault copy is logged as a conflict naming the link."""
    proj, vault = _local_repo(tmp_path)
    (proj / "CLAUDE.local.md").write_text("mine", encoding="utf-8")
    _start(tmp_path, proj, vault)
    logged = _hooks_log(tmp_path)
    assert f"local conflict: CLAUDE.local.md at {proj.resolve() / 'CLAUDE.local.md'}" in logged
    assert "local conflict 1" in logged
    assert "local unavailable" not in logged


def test_sessionstart_logs_a_tracked_local_md(tmp_path: Path) -> None:
    """Verify a CLAUDE.local.md git tracks is logged as tracked and left alone."""
    proj, vault = _local_repo(tmp_path)
    (proj / "CLAUDE.local.md").write_text("committed", encoding="utf-8")
    subprocess.run(
        ["git", "add", "-f", "CLAUDE.local.md"],
        cwd=proj,
        check=True,
        capture_output=True,
        env=clean_environ(),
    )
    _start(tmp_path, proj, vault)
    logged = _hooks_log(tmp_path)
    assert "local tracked" in logged
    assert not (proj / "CLAUDE.local.md").is_symlink()


def test_sessionstart_links_a_linked_worktree_at_its_own_top_level(tmp_path: Path) -> None:
    """Verify a worktree gets its own link and the ignore entry lands in the shared exclude."""
    proj, vault = _local_repo(tmp_path)
    worktree = tmp_path / "wt"
    subprocess.run(
        ["git", "worktree", "add", "-q", str(worktree), "-b", "other"],
        cwd=proj,
        check=True,
        capture_output=True,
        env=clean_environ(),
    )
    sub = worktree / "sub"
    sub.mkdir()
    # A person's global gitignore may already name the file, which would skip the entry.
    env = {**_isolated_env(tmp_path, sub, vault=vault), "XDG_CONFIG_HOME": str(tmp_path / "xdg")}

    proc = _run("sessionstart", {"cwd": str(sub), "source": "startup"}, env)

    assert proc.returncode == 0, proc.stderr

    link = worktree / "CLAUDE.local.md"
    assert link.is_symlink()
    assert link.readlink() == vault / "projects" / proj.name / "local" / "CLAUDE.local.md"
    assert not (sub / "CLAUDE.local.md").exists()
    assert not (proj / "CLAUDE.local.md").is_symlink()
    shared = proj / ".git" / "info" / "exclude"
    assert "CLAUDE.local.md" in shared.read_text(encoding="utf-8").splitlines()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_sessionstart_logs_local_unreadable_and_injects_no_block(tmp_path: Path) -> None:
    """Verify a linked copy the hook cannot read is logged and adds no block."""
    proj, vault = _local_repo(tmp_path)
    target = vault / "projects" / proj.name / "local" / "CLAUDE.local.md"
    target.chmod(0)
    try:
        context = _start(tmp_path, proj, vault)
    finally:
        target.chmod(0o644)
    assert "local unreadable" in _hooks_log(tmp_path)
    assert "linked from the vault" not in context


def test_sessionstart_links_skills_and_rules_and_names_them(tmp_path: Path) -> None:
    """Verify skills and rules are linked and named, and only CLAUDE.local.md is injected."""
    # Given a vault holding CLAUDE.local.md, one skill, and one rule
    proj, vault = _local_repo(tmp_path)
    claude = vault / "projects" / proj.name / "local" / "claude"
    (claude / "skills" / "a").mkdir(parents=True)
    (claude / "skills" / "a" / "SKILL.md").write_text("SKILL-BODY", encoding="utf-8")
    (claude / "rules").mkdir(parents=True)
    (claude / "rules" / "b.md").write_text("RULE-BODY", encoding="utf-8")

    # When the first session starts
    context = _start(tmp_path, proj, vault)

    # Then every entry is linked
    assert (proj / "CLAUDE.local.md").is_symlink()
    assert (proj / ".claude" / "skills" / "a").is_symlink()
    assert (proj / ".claude" / "rules" / "b.md").is_symlink()
    # And CLAUDE.local.md is injected under its note, but no skill or rule body is
    assert f"{sessionstart.LOCAL_LINKED_NOTE}\n\nCANARY-LOCAL" in context
    assert "SKILL-BODY" not in context
    assert "RULE-BODY" not in context
    # And one line names both, when they load, and the import approval a rule waits on
    line = next(x for x in context.splitlines() if "skills/a" in x)
    assert "rules/b.md" in line
    assert "next session" in line
    assert "Allow external CLAUDE.md file imports?" in line
    assert "local created 3" in _hooks_log(tmp_path)


class _LinkVault:
    """A VaultCLI stand-in whose `local sync` payload and command name are fixed."""

    def __init__(self, payload: dict[str, object] | None) -> None:
        self.payload = payload
        self.command = "/opt/plugin/bin/sessionmemory"

    def sync_local(self, **_kwargs: object) -> dict[str, object] | None:
        return self.payload


def _local_block(payload: dict[str, object] | None, tmp_path: Path) -> tuple[list[str], list[str]]:
    clauses: list[str] = []
    blocks = sessionstart._local_block(
        _LinkVault(payload),
        SessionMemoryConfig(),
        cwd=tmp_path,
        clauses=clauses,
        log=logging.getLogger("test.local"),
    )
    return blocks, clauses


def _entry(name: str, status: str, kind: str = "skill") -> dict[str, str]:
    return {"kind": kind, "name": name, "status": status, "link": f"/p/{name}", "target": "/v"}


@pytest.mark.parametrize(
    ("payload", "clause"),
    [
        pytest.param(None, "local unavailable", id="no-answer"),
        pytest.param({"link": "x", "status": "created"}, "local unavailable", id="no-entries"),
        pytest.param({"entries": "x"}, "local unavailable", id="entries-not-a-list"),
        pytest.param({"status": "refused"}, "local refused", id="refused"),
        pytest.param({"entries": []}, "local none", id="nothing-to-report"),
    ],
)
def test_local_block_names_a_payload_with_nothing_linked(
    tmp_path: Path, payload: dict[str, object] | None, clause: str
) -> None:
    """Verify a payload that links nothing adds no block and one clause saying why."""
    blocks, clauses = _local_block(payload, tmp_path)

    assert blocks == []
    assert clauses == [clause]


def test_local_block_counts_statuses_in_a_fixed_order(tmp_path: Path, caplog) -> None:
    """Verify the clause counts each status in order, omits zeros, and logs each conflict."""
    # Given a payload listing statuses out of order, with nothing newly created
    payload = {
        "entries": [
            _entry("rules/c.md", "conflict", kind="rule"),
            _entry("skills/b", "removed"),
            _entry("skills/a", "present"),
            _entry("CLAUDE.local.md", "tracked", kind="local-md"),
            _entry("skills/d", "present"),
            _entry("skills/e", "conflict"),
        ]
    }

    # When building the block
    with caplog.at_level(logging.INFO, logger="test.local"):
        blocks, clauses = _local_block(payload, tmp_path)

    # Then nothing is injected and the counts read in the fixed order
    assert blocks == []
    assert clauses == ["local present 2, tracked 1, removed 1, conflict 2"]
    assert "local conflict: rules/c.md at /p/rules/c.md" in caplog.messages
    assert "local conflict: skills/e at /p/skills/e" in caplog.messages


def test_local_block_names_only_skills_when_no_rule_was_created(tmp_path: Path) -> None:
    """Verify a created skill alone gets the next-session line without the import approval."""
    blocks, clauses = _local_block({"entries": [_entry("skills/a", "created")]}, tmp_path)

    assert len(blocks) == 1
    assert "skills/a" in blocks[0]
    assert "next session" in blocks[0]
    assert "Allow external CLAUDE.md file imports?" not in blocks[0]
    assert clauses == ["local created 1"]


def test_local_block_asks_about_pending_work(tmp_path: Path) -> None:
    """Verify pending adoptions and a settings difference become one block telling the agent to ask."""
    payload = {
        "entries": [],
        "pending": {
            "adopt": ["rules/r.md"],
            "settings": {
                "state": "differs",
                "checkout": {
                    "path": "/p/.claude/settings.local.json",
                    "mtime": "2026-10-26T14:02:11Z",
                },
                "vault": {"path": "/v/settings.local.json", "mtime": "2026-10-25T09:40:00Z"},
                "summary": ["permissions.allow: 3 only in the checkout"],
            },
        },
    }

    blocks, clauses = _local_block(payload, tmp_path)

    assert len(blocks) == 1
    block = blocks[0]
    assert "rules/r.md" in block
    assert "differs" in block
    assert "2026-10-26T14:02:11Z" in block
    assert "2026-10-25T09:40:00Z" in block
    assert "permissions.allow: 3 only in the checkout" in block
    assert "ask the person" in block
    assert '"Adopt .claude/rules/r.md into the vault?"' in block
    assert "Which copy wins?" in block
    assert "`/opt/plugin/bin/sessionmemory <the command shown> --cwd .`" in block
    assert "(local sync --keep-settings checkout)" in block
    assert "(yes: local adopt rules/r.md, no: local decline rules/r.md)" in block
    assert "one `local decline`" in block
    assert "--keep-settings" in block
    assert "new session" in block
    assert clauses == ["local none, pending 2"]


@pytest.mark.parametrize(
    ("state", "in_main_checkout", "question", "flag"),
    [
        (
            "checkout only",
            False,
            '"Copy .claude/settings.local.json into the vault?"',
            "--keep-settings checkout",
        ),
        ("vault only", False, "Copy it into this checkout?", "--keep-settings vault"),
        ("vault only", True, "Copy it into the main checkout?", "--keep-settings vault"),
    ],
)
def test_local_block_asks_one_sided_settings(
    tmp_path: Path, state: str, *, in_main_checkout: bool, question: str, flag: str
) -> None:
    """Verify settings on one side only become a yes-or-no question naming its flag.

    In a git worktree the question names the main checkout, whose copy Claude Code reads.
    """
    settings = {"state": state, "summary": [], "in_main_checkout": in_main_checkout}
    payload = {"entries": [], "pending": {"adopt": [], "settings": settings}}

    blocks, _ = _local_block(payload, tmp_path)

    assert question in blocks[0]
    assert flag in blocks[0]
    assert "Which copy wins?" not in blocks[0]


def test_local_block_without_pending_adds_no_ask(tmp_path: Path) -> None:
    """Verify a payload with nothing pending adds no block."""
    payload = {
        "entries": [_entry("skills/a", "present")],
        "pending": {"adopt": [], "settings": None},
    }

    blocks, clauses = _local_block(payload, tmp_path)

    assert blocks == []
    assert clauses == ["local present 1"]


def test_sessionstart_asks_about_differing_settings(tmp_path: Path) -> None:
    """Verify a real start links the vault's skill and asks about differing settings."""
    proj, vault = _local_repo(tmp_path)
    skill = vault / "projects" / proj.name / "local" / "claude" / "skills" / "deploy"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("# deploy\n", encoding="utf-8")
    vault_settings = vault / "projects" / proj.name / "local" / "claude" / "settings.local.json"
    vault_settings.write_text('{"permissions": {"allow": ["A"]}}', encoding="utf-8")
    (proj / ".claude").mkdir(exist_ok=True)
    (proj / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")

    context = _start(tmp_path, proj, vault)

    assert (proj / ".claude" / "skills" / "deploy").is_symlink()
    assert "--keep-settings" in context
    assert "permissions: only in the vault" in context
    assert (proj / ".claude" / "settings.local.json").read_text(encoding="utf-8") == "{}"
    assert "pending 1" in _hooks_log(tmp_path)


def test_local_block_leaves_path_entries_out_of_the_load_note(tmp_path: Path) -> None:
    """Verify a linked adopted path is counted but not named as loading next session."""
    payload = {"entries": [_entry(".claude/t.toml", "created", kind="path")], "pending": {}}

    blocks, clauses = _local_block(payload, tmp_path)

    assert blocks == []
    assert clauses == ["local created 1"]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("skills/a", ".claude/skills/a"),
        ("rules/b.md", ".claude/rules/b.md"),
        ("CLAUDE.local.md", "CLAUDE.local.md"),
        (".claude/t.toml", ".claude/t.toml"),
        ("notes/x.md", "notes/x.md"),
    ],
)
def test_relpath_prefixes_only_skill_and_rule_names(name: str, expected: str) -> None:
    """Verify only skill and rule names gain the .claude/ prefix."""
    assert sessionstart._relpath(name) == expected


def test_local_block_relays_declined_problems(tmp_path: Path) -> None:
    """Verify a declined file sync could not read reaches the session as a block naming it."""
    payload = {"entries": [], "pending": {}, "declined_problems": ["the file cannot be read"]}

    blocks, _ = _local_block(payload, tmp_path)

    assert len(blocks) == 1
    assert "declined.toml" in blocks[0]
    assert "the file cannot be read" in blocks[0]


def test_local_block_relays_manifest_problems(tmp_path: Path) -> None:
    """Verify manifest problems from sync reach the session as a block naming them."""
    payload = {"entries": [], "pending": {}, "manifest_problems": ["'../x' is not a plain path"]}

    blocks, _ = _local_block(payload, tmp_path)

    assert len(blocks) == 1
    assert "entries.toml" in blocks[0]
    assert "'../x' is not a plain path" in blocks[0]


# ---------------------------------------------------------------------------
# Vault sync
# ---------------------------------------------------------------------------


def _vault_with_remote(tmp_path: Path, proj: Path) -> tuple[Path, Path]:
    """A registered vault pushed to a bare remote, and a second clone standing in for another machine."""
    vault = _git_vault(tmp_path, proj)
    git("add", "-A", cwd=vault)
    git("commit", "-q", "-m", "seed", cwd=vault)
    remote = tmp_path / "remote.git"
    git("init", "-q", "--bare", str(remote), cwd=tmp_path)
    git("remote", "add", "origin", str(remote), cwd=vault)
    git("push", "-q", "-u", "origin", "HEAD", cwd=vault)
    other = tmp_path / "other-machine"
    git("clone", "-q", str(remote), str(other), cwd=tmp_path)
    identify(other)
    return vault, other


def _global_config(tmp_path: Path, text: str) -> None:
    config = tmp_path / "home" / ".claude" / "sessionmemory.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("sync_on", [True, False], ids=["sync-on", "sync-off"])
def test_sessionstart_pulls_the_other_machines_pages_only_when_sync_is_on(
    tmp_path: Path, *, sync_on: bool
) -> None:
    """Verify a session starts with the pages another machine pushed, when sync is on."""
    # Given another machine pushed a learning to the vault's remote
    proj = tmp_path / "proj"
    proj.mkdir()
    vault, other = _vault_with_remote(tmp_path, proj)
    push_file(other, "projects/proj/learnings/from-other.md", "# From the other machine\n")
    env = _isolated_env(tmp_path, proj, vault=vault)
    if sync_on:
        _global_config(tmp_path, "[vault]\nsync = true\n")

    # When SessionStart runs on this machine
    proc = _run("sessionstart", {"cwd": str(proj), "source": "startup"}, env)

    # Then the page is here only when sync is on
    assert proc.returncode == 0, proc.stderr
    assert (vault / "projects/proj/learnings/from-other.md").exists() is sync_on


def test_sessionstart_tells_the_session_when_sync_stops_on_a_conflict(tmp_path: Path) -> None:
    """Verify a conflict reaches the session even when memory injection is off."""
    # Given both machines changed the same backlog line
    proj = tmp_path / "proj"
    proj.mkdir()
    vault, other = _vault_with_remote(tmp_path, proj)
    push_file(other, "projects/proj/backlog.md", "- from the other machine\n")
    (vault / "projects/proj/backlog.md").write_text("- from this machine\n", encoding="utf-8")
    _global_config(tmp_path, "[vault]\nsync = true\n[inject]\nenabled = false\n")
    env = _isolated_env(tmp_path, proj, vault=vault)

    # When SessionStart runs on this machine
    proc = _run("sessionstart", {"cwd": str(proj), "source": "startup"}, env)

    # Then the session is told sync stopped, naming the file
    assert proc.returncode == 0, proc.stderr
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert NOTICE_LEAD in context
    assert "projects/proj/backlog.md" in context


@pytest.mark.parametrize(
    ("sync_on", "sweep_started", "expect_sync"),
    [(True, False, True), (True, True, False), (False, False, False)],
    ids=["no-sweep", "sweep-will-sync", "sync-off"],
)
def test_sessionend_starts_a_background_sync_only_when_no_sweep_will(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    sync_on: bool,
    sweep_started: bool,
    expect_sync: bool,
) -> None:
    """Verify a session that ends without a sweep still gets its commit pushed, in the background."""
    import logging

    import sessionend  # ty: ignore[unresolved-import]

    # Given a vault, and a sweep that either started a worker or did not
    proj = tmp_path / "proj"
    proj.mkdir()
    vault = _git_vault(tmp_path, proj)
    monkeypatch.setenv(ROOT_ENV, str(vault))
    monkeypatch.setattr(sessionend, "run_sweep", lambda *_a, **_k: sweep_started)
    detached: list[str] = []
    monkeypatch.setattr(
        sessionend.daemon, "detach", lambda _work, *, out_path, name: detached.append(name) or True
    )

    # When SessionEnd runs
    sessionend._run(
        {"cwd": str(proj)},
        SessionMemoryConfig(vault_sync=sync_on),
        store=_store(tmp_path, proj),
        log=logging.getLogger("test"),
    )

    # Then a background sync starts only when nothing else will push
    assert (detached == ["sync"]) is expect_sync
