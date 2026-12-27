"""Fixtures shared across the test suite."""

from __future__ import annotations

import os

import pytest
import tomli_w
from nclutils import ask

from sessionmemory.commands import _common
from sessionmemory.lib import config
from sessionmemory.lib.bootstrap import initialize
from tests._vault_guard import install_vault_guard

# Runs at import, before any fixture repoints the environment at a throwaway vault
install_vault_guard()


@pytest.fixture(autouse=True)
def _stub_embedder(monkeypatch) -> None:
    """Select the deterministic embedder for the whole suite.

    The real model costs seconds per load and downloads 520MB on a machine with no cached
    copy, and no test here depends on a real embedding.
    """
    monkeypatch.setenv("SESSIONMEMORY_EMBEDDER", "stub")


@pytest.fixture(autouse=True)
def _isolated_config_file(tmp_path, monkeypatch) -> None:
    """Point the CLI's config file at a path that does not exist.

    `vault_root` falls back to `~/.claude/sessionmemory.toml` when the environment is
    unset, so a test of the unset case would otherwise read the developer's real file.
    """
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config" / "sessionmemory.toml")


@pytest.fixture
def write_config():
    """Return a function that writes text to the CLI's config file."""

    def write(text: str) -> None:
        config.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        config.CONFIG_FILE.write_text(text, encoding="utf-8")

    return write


@pytest.fixture
def write_exclude(write_config):
    """Return a function that writes the `[projects] exclude` list to the CLI's config file."""

    def write(*entries: object) -> None:
        write_config(tomli_w.dumps({"projects": {"exclude": list(entries)}}))

    return write


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """Build an initialized vault and point the environment at it."""
    root = tmp_path / "vault"
    initialize(root)
    monkeypatch.setenv("SESSIONMEMORY_VAULT", str(root))
    return root


@pytest.fixture(autouse=True)
def _git_identity(tmp_path_factory, monkeypatch) -> None:
    """Give git a committer identity that does not depend on the machine.

    Fixtures commit into throwaway repositories, and git refuses a commit with no
    identity on a host where it cannot derive one from the login and hostname, which a
    CI runner is. Pointing `GIT_CONFIG_GLOBAL` at a file of our own also keeps a
    developer's real global config, such as commit signing, out of the suite. The hooks
    strip `GIT_`-prefixed variables before running git, so their tests set a repo-local
    identity themselves.

    Every `GIT_`-prefixed variable is dropped first. Git exports `GIT_INDEX_FILE` and
    its siblings into a pre-commit hook, and a suite run from one would otherwise point
    every throwaway repository's git at the index of the repository being committed.
    """
    for name in list(os.environ):
        if name.startswith("GIT_"):
            monkeypatch.delenv(name)
    config = tmp_path_factory.mktemp("git") / "config"
    config.write_text('[user]\n\tname = "Test"\n\temail = "test@example.com"\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # Code that drops `GIT_`-prefixed variables never sees the two above, so it would read
    # the developer's real global config and ignore file from HOME instead.
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    # Project roots are machine-local state, so a run must never read or write the
    # developer's own.
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))


@pytest.fixture
def switch_machine(monkeypatch, tmp_path):
    """Return a function that moves the test to a second machine with no project roots.

    Roots are machine-local, so a project registered before the switch has its remotes
    on the second machine but no root there.
    """

    def switch() -> None:
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "second-machine"))

    return switch


@pytest.fixture
def on_terminal(monkeypatch):
    """Return a factory that puts commands on a terminal and answers each question from a map.

    Each key is a fragment of a question and its value the start of the answer to pick.
    The factory returns the list the questions asked are appended to.
    """

    def factory(answers: dict[str, str]) -> list[str]:
        asked: list[str] = []

        def choose(choices: list[tuple[str, object]], message: str) -> object:
            asked.append(message)
            for fragment, answer in answers.items():
                if fragment in message:
                    return next(value for title, value in choices if title.startswith(answer))
            msg = f"unexpected question: {message}"
            raise AssertionError(msg)

        monkeypatch.setattr(_common, "interactive", lambda: True)
        monkeypatch.setattr(ask, "choose_one_from_list", choose)
        return asked

    return factory
