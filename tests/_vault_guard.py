"""Refuse every file access the test suite makes inside the developer's real vault.

The suite points the CLI at throwaway vaults through fixtures, but a fixture that is
missed, or code that reads a path before the fixture runs, would otherwise read or write
the vault the developer works from. An audit hook sees every open, listing, and database
connection in the process, so it catches those paths no matter which code takes them.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

from sessionmemory.lib import config

if TYPE_CHECKING:
    from collections.abc import Iterable

# Each audited event mapped to the positions of its arguments that name a path
_PATH_ARGUMENTS: dict[str, tuple[int, ...]] = {
    "open": (0,),
    "os.listdir": (0,),
    "os.scandir": (0,),
    "os.chdir": (0,),
    "sqlite3.connect": (0,),
    "shutil.copytree": (0, 1),
    "shutil.rmtree": (0,),
}


def real_vault_roots() -> tuple[str, ...]:
    """Return the real vault's directory as the CLI would find it, before any fixture runs.

    Read `SESSIONMEMORY_VAULT`, then `[vault] root` in the config file, the CLI's own
    precedence. Both the path as written and its resolved form are returned, since a test
    may reach the vault through either when a symlink sits on the way.

    Returns:
        tuple[str, ...]: The vault's absolute paths, or an empty tuple on a machine with no
            vault directory.
    """
    raw = os.environ.get(config.VAULT_ENV_VAR)
    if not raw:
        try:
            raw = config._configured_root()
        except config.VaultNotConfiguredError:
            # The CLI cannot reach a vault through an unreadable config file either
            return ()
    if not raw:
        return ()
    written = os.path.abspath(os.path.expanduser(raw))  # noqa: PTH100, PTH111
    if not os.path.isdir(written):  # noqa: PTH112
        return ()
    return tuple(dict.fromkeys([written, os.path.realpath(written)]))


class VaultAccessGuard:
    """Audit hook that raises when an audited path lies inside a guarded root.

    The check is a string prefix test on absolute paths, never a filesystem lookup, since
    the hook runs on every open in the process.
    """

    def __init__(self, roots: Iterable[str]) -> None:
        self._roots = tuple(os.path.abspath(root) for root in roots)  # noqa: PTH100
        self._prefixes = tuple(root.rstrip(os.sep) + os.sep for root in self._roots)

    def __call__(self, event: str, args: tuple[object, ...]) -> None:
        """Raise when the event touches a path inside a guarded root.

        Args:
            event: The audit event name.
            args: The event's arguments.

        Raises:
            PermissionError: If a path argument of an audited event is inside a guarded root.
        """
        positions = _PATH_ARGUMENTS.get(event)
        if positions is None:
            return
        for position in positions:
            if position >= len(args):
                continue
            path = self._absolute(args[position])
            if path is None:
                continue
            for root, prefix in zip(self._roots, self._prefixes, strict=True):
                if path == root or path.startswith(prefix):
                    msg = f"tests must not touch the real vault at {root}: {event} on {path}"
                    raise PermissionError(msg)

    @staticmethod
    def _absolute(value: object) -> str | None:
        """Return a path argument as an absolute string, or None when it names no path.

        A file descriptor or a missing argument names no path to check.
        """
        if not isinstance(value, str | bytes | os.PathLike):
            return None
        return os.path.abspath(os.fsdecode(value))  # noqa: PTH100


def install_vault_guard() -> None:
    """Install the guard for the real vault, or nothing on a machine without one.

    An audit hook cannot be removed, so install it once, at the start of the run.
    """
    roots = real_vault_roots()
    if roots:
        sys.addaudithook(VaultAccessGuard(roots))
