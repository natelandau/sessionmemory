"""Shared git helpers for the hook tests.

Every call runs under `clean_environ()`, so a suite started from a git hook or a worktree
never points git at the checkout it runs from.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from tests._env import clean_environ

if TYPE_CHECKING:
    from pathlib import Path


def git(*args: str, cwd: Path) -> str:
    """Run git in `cwd` and return its stripped stdout, failing the test on any error."""
    proc = subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, env=clean_environ()
    )
    return proc.stdout.strip()


def identify(repo: Path) -> None:
    """Give `repo` a committer, since the tests' HOME holds no git identity."""
    git("config", "user.email", "t@example.org", cwd=repo)
    git("config", "user.name", "t", cwd=repo)


def init_repo(repo: Path) -> Path:
    """Create a repository on `main` with an identity and one empty commit."""
    repo.mkdir(parents=True, exist_ok=True)
    git("init", "-q", "-b", "main", ".", cwd=repo)
    identify(repo)
    git("commit", "-q", "--allow-empty", "-m", "init", cwd=repo)
    return repo


def commit_file(repo: Path, path: str, text: str) -> None:
    """Write `path` under `repo` and commit everything."""
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git("add", "-A", cwd=repo)
    git("commit", "-q", "-m", f"write {path}", cwd=repo)


def push_file(repo: Path, path: str, text: str) -> None:
    """Commit `path` and push it, as another machine adding to the shared remote."""
    commit_file(repo, path, text)
    git("push", "-q", cwd=repo)


def remote_with_clones(base: Path, *names: str) -> tuple[Path, list[Path]]:
    """A bare remote on `main` holding one commit, cloned once per name under `base`.

    Each clone has an identity and tracks `origin/main`.
    """
    base.mkdir(parents=True, exist_ok=True)
    remote = base / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(remote), cwd=base)
    seed = init_repo(base / "seed")
    git("remote", "add", "origin", str(remote), cwd=seed)
    git("push", "-q", "-u", "origin", "main", cwd=seed)
    clones = []
    for name in names:
        clone = base / name
        git("clone", "-q", str(remote), str(clone), cwd=base)
        identify(clone)
        clones.append(clone)
    return remote, clones
