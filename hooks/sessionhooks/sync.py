"""Keep the vault in step with its git remote, for people who use one vault on several machines.

Opt-in through `[vault] sync` in the global config. A vault with no remote is left alone
before anything else runs, since many vaults live on one machine only.

One sync fetches the upstream branch, takes the remote's commits when it moved, and
pushes when the vault is ahead. It never forces a push and never writes a merge commit.
Only commits that are not on the remote are ever rewritten.

When both sides have commits, the rebase runs in a temporary worktree outside the vault,
never in the vault itself. Other sessions on this machine write pages while a sync runs,
and a rebase that stops on a conflict and is aborted in place resets the working tree,
discarding their edits. `git reset --keep` then moves the vault's branch to the result,
or straight to the remote's commit when there is nothing to rebase. That command
refuses, rather than overwrites, when a file it would change holds an uncommitted edit,
so a concurrent edit is never lost.

Three locks keep a sync from changing files under someone else:

- the sync lock, one per vault, so two syncs on one machine never run at once;
- every sweep worker's lock, since a sync would change pages a worker is writing;
- the registry's own write lock (a `flock` on `_system/`, the one the CLI takes around
  every load-modify-save of `registry.toml`), held only around the `reset --keep`, so a
  CLI save from a load made before it cannot revert the other machine's entries. The
  fetch and the rebase run without it, so a slow network never stalls a CLI write.

Each is taken without waiting. A held lock skips this sync, and the next one catches up.

Failures a person must fix (a conflict, a remote that cannot be reached, a branch with no
upstream) come back as a notice that SessionStart shows. A push rejected because the
remote moved again is not one: the next sync rebases and pushes.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sessionhooks import log
from sessionhooks.commit import run_git, unsafe_reason, work_tree_prefix
from sessionhooks.locks import Lock, any_in_progress
from sessionhooks.store import state_dir_for

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Mapping
    from pathlib import Path

_log = log.logger("sync")

# Local git calls; a healthy vault answers each in well under a second.
SYNC_GIT_TIMEOUT = 5
# Fetch and push, which wait on the network.
SYNC_NETWORK_TIMEOUT = 15
# The rebase, which re-signs every replayed commit when the person signs commits.
SYNC_REBASE_TIMEOUT = 20

NOTICE_LEAD = "Vault sync stopped"

# How many paths a notice names before it stops listing.
_NOTICE_PATHS = 5
# Words git prints when a push lost a race with another push.
_REJECTED_MARKERS = ("[rejected]", "non-fast-forward", "fetch first")
_BATCH_SSH = "ssh -o BatchMode=yes"
# The folder whose descriptor the CLI's `registry.locked` flocks. Mirrors the CLI's
# `SYSTEM_DIR`, spelled out because hooks import nothing from `src/`.
_SYSTEM_DIR = "_system"
# Every sync git call runs in the C locale, since the sync reads git's messages.
_MESSAGES_ENV = {"LC_ALL": "C"}
# Fetch and push only: keep git, Git Credential Manager, and other interactive helpers
# from opening a prompt nobody can answer.
_NO_PROMPT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GCM_INTERACTIVE": "never",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "credential.interactive",
    "GIT_CONFIG_VALUE_0": "never",
}


@dataclass(frozen=True, slots=True)
class SyncOutcome:
    """What one sync did, and what a person must fix when it could not finish."""

    pulled: bool = False
    pushed: bool = False
    skip_reason: str = ""
    failure: str = ""
    notice: str = ""

    def describe(self) -> str:
        """The outcome as one log-line clause."""
        if self.skip_reason:
            return f"sync skipped: {self.skip_reason}"
        if self.failure:
            return f"sync failed: {self.failure}"
        done = [word for word, did in (("pulled", self.pulled), ("pushed", self.pushed)) if did]
        return f"sync: {', '.join(done) or 'up to date'}"


def _vault_state_dir(root: Path, *, env: Mapping[str, str]) -> Path:
    """This machine's state folder for one vault, beside each project's."""
    return state_dir_for(f"vault:{root.resolve()}", env=env)


def sync_lock_path(root: Path, *, env: Mapping[str, str]) -> Path:
    """The machine-local lock file that keeps two syncs of `root` from running at once."""
    return _vault_state_dir(root, env=env) / "sync.lock"


def _rebase_worktree_path(root: Path, *, env: Mapping[str, str]) -> Path:
    """Where the sync rebases: machine-local and outside the vault."""
    return _vault_state_dir(root, env=env) / "rebase"


def _name_paths(paths: list[str]) -> str:
    """Up to `_NOTICE_PATHS` paths for a notice, with a count of the rest."""
    shown = ", ".join(paths[:_NOTICE_PATHS])
    more = len(paths) - _NOTICE_PATHS
    return f"{shown} and {more} more" if more > 0 else shown


def _git_message(proc: subprocess.CompletedProcess[str] | None) -> str:
    """Git's own reason for a failure, with any file list it printed under it.

    Prefers an `error:`, `fatal:`, or `!` line over the `To <url>` header and `remote:`
    lines a push prints first.
    """
    if proc is None:
        return "git did not finish"
    lines = (proc.stderr or "").splitlines()
    start: int | None = None
    fallback: int | None = None
    for index, line in enumerate(lines):
        text = line.strip()
        if not text:
            continue
        if text.startswith(("error:", "fatal:", "!")):
            start = index
            break
        if fallback is None and not line.startswith("To "):
            fallback = index
    start = start if start is not None else fallback
    if start is None:
        return f"git exited {proc.returncode}"
    paths: list[str] = []
    for line in lines[start + 1 :]:
        if not line[:1].isspace() or not line.strip():
            break
        paths.append(line.strip())
    message = lines[start].strip().rstrip(":")
    return f"{message}: {_name_paths(paths)}" if paths else message


def _stopped(root: Path, what: str, *, pulled: bool = False) -> SyncOutcome:
    """A failure a person must fix, with the notice SessionStart shows for it."""
    notice = f"{NOTICE_LEAD}: {what}. Fix it with git in {root}; the next session resumes syncing."
    return SyncOutcome(pulled=pulled, failure=what, notice=notice)


def _network_env(env: Mapping[str, str], *, ssh_configured: bool) -> dict[str, str]:
    """The variables fetch and push run with: no prompts, and ssh in batch mode.

    A person's own `GIT_SSH_COMMAND`, `GIT_SSH`, or `core.sshCommand` is used as it is.
    """
    network = dict(_NO_PROMPT_ENV)
    for name in ("GIT_SSH_COMMAND", "GIT_SSH"):
        if env.get(name):
            network[name] = env[name]
            return network
    if not ssh_configured:
        network["GIT_SSH_COMMAND"] = _BATCH_SSH
    return network


@dataclass(frozen=True, slots=True)
class _Upstream:
    remote: str
    # The branch on the remote, as `refs/heads/<name>`, which fetch reads and push writes.
    ref: str
    # This machine's copy of that branch, as `refs/remotes/<remote>/<name>`.
    tracking: str


class _VaultSync:
    """One sync of one vault: preconditions, then fetch, take the remote's commits, push."""

    def __init__(self, root: Path, env: Mapping[str, str]) -> None:
        self.root = root
        self.env = env
        self.network_env: dict[str, str] = {}

    def git(
        self,
        *args: str,
        timeout: int = SYNC_GIT_TIMEOUT,
        cwd: Path | None = None,
        network: bool = False,
    ) -> subprocess.CompletedProcess[str] | None:
        extra = {**_MESSAGES_ENV, **(self.network_env if network else {})}
        return run_git(cwd or self.root, *args, env=self.env, timeout=timeout, extra_env=extra)

    def ok(self, *args: str, cwd: Path | None = None) -> str | None:
        """Run a local git command; its stdout on success, else None."""
        proc = self.git(*args, cwd=cwd)
        if proc is None or proc.returncode != 0:
            return None
        return proc.stdout

    def has_remote(self) -> bool:
        """Report whether any remote is configured, settling the network env in the same call."""
        listed = self.ok("config", "--get-regexp", r"^(remote\..*\.url|core\.sshcommand)$") or ""
        keys = [line.split(" ", 1)[0] for line in listed.splitlines()]
        self.network_env = _network_env(self.env, ssh_configured="core.sshcommand" in keys)
        return any(key.startswith("remote.") for key in keys)

    def upstream(self) -> _Upstream | SyncOutcome:
        """The branch this vault syncs with, or why the sync stops before the network."""
        inside, prefix = work_tree_prefix(self.root, env=self.env, timeout=SYNC_GIT_TIMEOUT)
        if not inside:
            return SyncOutcome(skip_reason="not a repository")
        if prefix:
            return SyncOutcome(skip_reason="vault inside another repository")
        unsafe = unsafe_reason(self.root, env=self.env, timeout=SYNC_GIT_TIMEOUT)
        if unsafe is not None:
            return SyncOutcome(skip_reason=unsafe)
        listed = self.ok(
            "for-each-ref",
            "--format=%(refname:short)%00%(upstream:remotename)%00%(upstream:remoteref)%00%(upstream)",
            (self.ok("symbolic-ref", "-q", "HEAD") or "").strip(),
        )
        if listed is None:
            return SyncOutcome(skip_reason="the branch's upstream could not be read")
        branch, *fields = listed.strip().split("\0")
        if len(fields) != 3 or not all(fields):  # noqa: PLR2004 - three upstream fields asked for
            what = f"branch {branch or 'HEAD'} has no upstream to pull from or push to"
            return SyncOutcome(skip_reason="no upstream", notice=_stopped(self.root, what).notice)
        remote, ref, tracking = fields
        return _Upstream(remote=remote, ref=ref, tracking=tracking)

    def counts(self, tracking: str, *, local: str = "HEAD") -> tuple[int, int] | None:
        """Commits only in `local` and commits only on the remote, in that order."""
        listed = self.ok("rev-list", "--left-right", "--count", f"{local}...{tracking}")
        ahead, _, behind = (listed or "").strip().partition("\t")
        if not ahead.isdigit() or not behind.isdigit():
            return None
        return int(ahead), int(behind)

    def rebased_tip(self, upstream: _Upstream, *, base: str) -> tuple[str | None, str]:
        """Rebase this machine's commits, up to `base`, onto the upstream in a temporary worktree.

        Returns the rebased commit, or None with what went wrong. The vault's own
        working tree is never touched, so a failed rebase discards nothing in it.
        """
        place = _rebase_worktree_path(self.root, env=self.env)
        self.remove_worktree(place)
        added = self.git("worktree", "add", "--detach", str(place), base)
        if added is None or added.returncode != 0:
            return None, f"preparing the rebase failed: {_git_message(added)}"
        try:
            rebased = self.git("rebase", upstream.tracking, cwd=place, timeout=SYNC_REBASE_TIMEOUT)
            if rebased is not None and rebased.returncode == 0:
                tip = (self.ok("rev-parse", "HEAD", cwd=place) or "").strip()
                return (tip, "") if tip else (None, "the rebased commit could not be read")
            listed = self.ok("diff", "--name-only", "--diff-filter=U", "-z", cwd=place) or ""
            conflicted = [path for path in listed.split("\0") if path]
            if not conflicted:
                return None, f"rebasing onto the remote failed: {_git_message(rebased)}"
            return None, f"rebasing onto the remote conflicts in {_name_paths(conflicted)}"
        finally:
            self.remove_worktree(place)

    def remove_worktree(self, place: Path) -> None:
        """Remove the temporary worktree and its bookkeeping, if a sync left one."""
        if not place.exists():
            return
        self.git("worktree", "remove", "--force", str(place))
        if place.exists():
            try:
                shutil.rmtree(place)
            except OSError:
                _log.exception("could not remove the rebase worktree at %s", place)
            self.git("worktree", "prune")

    def move_branch(self, tip: str, *, base: str) -> SyncOutcome | None:
        """Point the vault's branch from `base` to `tip`, keeping every uncommitted edit.

        Returns None on success. Skips when the branch is no longer at `base`: another
        session committed during the sync, and resetting would drop that commit and
        revert its files on disk. The next sync takes it along.
        """
        system = self.root / _SYSTEM_DIR
        registry = Lock(system, create=False) if system.is_dir() else None
        if registry is not None and not registry.acquire():
            reason = f"registry lock unavailable: {registry.error}" if registry.error else ""
            return SyncOutcome(skip_reason=reason or "registry being written")
        try:
            if (self.ok("rev-parse", "HEAD") or "").strip() != base:
                return SyncOutcome(skip_reason="the vault gained a commit during the sync")
            moved = self.git("reset", "--keep", tip)
        finally:
            if registry is not None:
                registry.release()
        if moved is not None and moved.returncode == 0:
            return None
        message = _git_message(moved)
        if "untracked" in message.lower():
            return _stopped(self.root, f"pulling from the remote failed: {message}")
        # Most often an uncommitted edit to a file the pull changes, or a commit holding the
        # index: the next commit and sync resolve either.
        return SyncOutcome(skip_reason=f"pull not applied: {message}")

    def run(self, own_sweep_lock: Path | None, *, only_when_ahead: bool) -> SyncOutcome:
        if not self.has_remote():
            return SyncOutcome(skip_reason="no remote")
        lock = Lock(sync_lock_path(self.root, env=self.env))
        if not lock.acquire():
            return SyncOutcome(skip_reason=lock.error or "another sync in progress")
        try:
            if any_in_progress(self.env, except_path=own_sweep_lock):
                return SyncOutcome(skip_reason="sweep in progress")
            upstream = self.upstream()
            if isinstance(upstream, SyncOutcome):
                return upstream
            if only_when_ahead and (self.counts(upstream.tracking) or (0, 0))[0] == 0:
                return SyncOutcome(skip_reason="nothing to push")
            return self.exchange(upstream)
        finally:
            lock.release()

    def exchange(self, upstream: _Upstream) -> SyncOutcome:  # noqa: PLR0911 - one return per outcome
        fetched = self.git(
            "fetch",
            "--quiet",
            upstream.remote,
            upstream.ref,
            timeout=SYNC_NETWORK_TIMEOUT,
            network=True,
        )
        if fetched is None or fetched.returncode != 0:
            return _stopped(
                self.root, f"fetching from {upstream.remote} failed: {_git_message(fetched)}"
            )
        # One read of the branch for the whole exchange, so a commit another session makes
        # mid-sync is detected rather than dropped by the reset.
        base = (self.ok("rev-parse", "HEAD") or "").strip()
        counts = self.counts(upstream.tracking, local=base) if base else None
        if counts is None:
            return _stopped(self.root, "the remote branch could not be compared")
        ahead, behind = counts
        if behind:
            tip, problem = (
                self.rebased_tip(upstream, base=base) if ahead else (upstream.tracking, "")
            )
            if tip is None:
                return _stopped(self.root, problem)
            stopped = self.move_branch(tip, base=base)
            if stopped is not None:
                return stopped
        if not ahead:
            return SyncOutcome(pulled=bool(behind))
        pushed = self.git(
            "push",
            "--quiet",
            upstream.remote,
            f"HEAD:{upstream.ref}",
            timeout=SYNC_NETWORK_TIMEOUT,
            network=True,
        )
        if pushed is not None and pushed.returncode == 0:
            return SyncOutcome(pulled=bool(behind), pushed=True)
        if any(marker in (pushed.stderr if pushed else "") for marker in _REJECTED_MARKERS):
            return SyncOutcome(pulled=bool(behind), failure="push rejected: the remote moved")
        return _stopped(
            self.root,
            f"pushing to {upstream.remote} failed: {_git_message(pushed)}",
            pulled=bool(behind),
        )


def sync_vault(
    root: Path,
    *,
    env: Mapping[str, str],
    own_sweep_lock: Path | None = None,
    only_when_ahead: bool = False,
) -> SyncOutcome:
    """Bring the vault in step with its remote so another machine sees what this one wrote.

    Never raises: a hook calls it, and a failed sync must never stop a session.

    Args:
        root: The vault root.
        env: The environment git runs with. Its `GIT_` variables are dropped.
        own_sweep_lock: The caller's own sweep lock, when a sweep worker calls this, so
            its own lock does not count as a sweep in progress.
        only_when_ahead: Skip before touching the network when this machine has nothing
            to push, for a session end whose pull nobody reads before the next start.

    Returns:
        SyncOutcome: What the sync did, and a notice when a person must act.
    """
    try:
        outcome = _VaultSync(root, env).run(own_sweep_lock, only_when_ahead=only_when_ahead)
    except Exception:  # noqa: BLE001 - a hook fails open; the traceback is logged
        _log.exception("sync crashed")
        return SyncOutcome(failure="crashed")
    _log.debug(outcome.describe())
    return outcome
