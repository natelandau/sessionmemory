"""Run work in a process that outlives the hook that started it.

Claude Code tears a session down as soon as its hooks return, and SessionEnd's hooks share
a 1.5s budget, so anything slower (the sweep's model pass, a vault sync over the network)
runs in a double-forked daemon. Double-fork plus `setsid` detaches it into its own session;
the hook reaps the intermediate child and returns at once. The daemon points its stdio at a
file before running, since a detached process still sharing the hook's stdout would corrupt
whatever the hook itself writes there.
"""

from __future__ import annotations

import contextlib
import os
from typing import TYPE_CHECKING

from sessionhooks import log

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

_log = log.logger("daemon")


def _redirect_stdio(out_path: Path) -> None:
    """Point stdin at /dev/null and stdout and stderr at `out_path`, appending."""
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out = os.open(str(out_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.dup2(out, 1)
        os.dup2(out, 2)
    except OSError:
        # The daemon still runs; only its stray output may reach the hook's streams.
        _log.exception("could not redirect the daemon's output to %s", out_path)


def detach(work: Callable[[], object], *, out_path: Path, name: str) -> bool:
    """Run `work` in a detached daemon so a hook can return before it finishes.

    Never raises in the calling process. A crash inside `work` is logged by the daemon.

    Args:
        work: What the daemon runs. Its return value is ignored.
        out_path: Where the daemon's stdout and stderr go.
        name: The word the log lines open with, such as `sweep` or `sync`.

    Returns:
        bool: True in the calling process once the daemon was forked off, False when a
            fork failed and nothing runs.
    """
    try:
        pid = os.fork()
    except OSError:
        _log.exception("%s skipped: fork failed", name)
        return False
    if pid > 0:
        with contextlib.suppress(OSError):
            os.waitpid(pid, 0)  # the grandchild reparents to init
        _log.info("%s spawned", name)
        return True
    # intermediate child
    try:
        os.setsid()
        pid2 = os.fork()
    except OSError:
        _log.exception("%s skipped: fork failed", name)
        os._exit(0)
    if pid2 > 0:
        os._exit(0)
    # grandchild: the daemon
    _redirect_stdio(out_path)
    try:
        work()
    except BaseException:  # noqa: BLE001 - no caller to report to
        _log.exception("%s worker crashed", name)
    os._exit(0)
