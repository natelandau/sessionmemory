"""Kernel `flock` locks the hooks share, and the probes that ask whether one is held.

Every lock here is a file that is never deleted: a holder that unlinked it while another
waited would let a third lock a fresh file at the same path, and two holders would then
each believe they held "the" lock. The kernel drops a lock when its holder exits, however
it exits, so no stale-lock recovery is needed.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
from typing import TYPE_CHECKING

from sessionhooks.store import LOCK_NAME, state_root

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from sessionhooks.store import Store


class Lock:
    """An exclusive `flock` on one path, taken without waiting; every operation fails open.

    `acquire` returns False both when another process holds the lock and when the
    lock cannot be taken at all. `error` tells the two apart: it is empty after
    contention and names the failure otherwise, since waiting on a lock file that
    cannot be opened would never end.

    With `create=False` the path must already exist and is opened read-only, which is
    how a lock on a directory is shared with a process that flocks that directory.
    """

    def __init__(self, path: Path, *, create: bool = True) -> None:
        self.path = path
        self.create = create
        self.error = ""
        self._fd: int | None = None

    def acquire(self) -> bool:
        """Take the lock without blocking; False when held elsewhere or unavailable."""
        self.error = ""
        if self._fd is not None:
            return True
        try:
            if self.create:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
            else:
                fd = os.open(self.path, os.O_RDONLY)
        except OSError as exc:
            self.error = str(exc)
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        except OSError as exc:
            os.close(fd)
            self.error = str(exc)
            return False
        self._fd = fd
        return True

    def release(self) -> None:
        """Drop the lock if this object holds it; never raises and never unlinks the file."""
        fd, self._fd = self._fd, None
        if fd is not None:
            with contextlib.suppress(OSError):
                os.close(fd)


def _held(path: Path) -> bool:
    """Report whether some process holds the lock at `path` right now.

    A lock that cannot be probed reads as free: the caller is deciding whether to
    commit, and a lock file nobody can open would otherwise block every commit.
    """
    if not path.exists():
        return False
    probe = Lock(path)
    if probe.acquire():
        probe.release()
        return False
    return not probe.error


def in_progress(store: Store) -> bool:
    """Report whether a sweep worker holds this project's lock right now."""
    return _held(store.lock_path)


def any_in_progress(env: Mapping[str, str], *, except_path: Path | None = None) -> bool:
    """Report whether any project's sweep worker on this machine holds its lock.

    A vault commit stages the whole vault, so committing while any sweep runs would
    capture that sweep's writes before it scrubs and shape-checks them. `except_path`
    lets a worker ask about every sweep but its own.
    """
    try:
        locks = sorted(state_root(env).glob(f"*/{LOCK_NAME}"))
    except OSError:
        return False
    excluded = except_path.resolve() if except_path is not None else None
    return any(_held(path) for path in locks if path.resolve() != excluded)
