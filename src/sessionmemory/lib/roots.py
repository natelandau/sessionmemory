"""Where each registered project's checkout is on this machine.

The vault syncs between machines, and a checkout's path is right on one machine only, so
roots live outside the vault in the XDG state directory. One machine can use more than
one vault, so the file holds one table per vault, keyed by the vault's resolved path,
each mapping a project slug to its absolute root.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import tomli_w

from sessionmemory.lib import atomic

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping


class RootsError(ValueError):
    """Raised when the roots file cannot be read, carrying the file's path for the report."""

    def __init__(self, message: str, path: Path) -> None:
        """Create the error.

        Args:
            message (str): What is wrong, naming the file.
            path (Path): The roots file.
        """
        super().__init__(message)
        self.path = path


def roots_path() -> Path:
    """Return the machine-local roots file, so callers and tests agree on one location.

    Returns:
        Path: `$XDG_STATE_HOME/sessionmemory/roots.toml`, or under `~/.local/state` when
            the variable is unset.
    """
    base = os.environ.get("XDG_STATE_HOME")
    state = Path(base) if base else Path.home() / ".local" / "state"
    return state / "sessionmemory" / "roots.toml"


def _vault_key(vault: Path) -> str:
    return str(vault.resolve())


def _read_all(path: Path) -> dict[str, dict[str, str]]:
    """Read every vault's table, refusing any shape `update` would never write.

    Raises:
        RootsError: When the file cannot be read or is not TOML, a vault's value is not
            a table, or a root is not a string.
    """
    if not path.is_file():
        return {}
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        msg = f"{path.name} cannot be read: {error}"
        raise RootsError(msg, path=path) from error

    tables: dict[str, dict[str, str]] = {}
    for vault, table in raw.items():
        if not isinstance(table, dict):
            msg = f"{path.name}: vault {vault!r} must be a table, got {type(table).__name__}"
            raise RootsError(msg, path=path)
        for slug, root in table.items():
            if not isinstance(root, str):
                msg = f"{path.name}: root for {slug!r} must be a string, got {type(root).__name__}"
                raise RootsError(msg, path=path)
        tables[vault] = dict(table)
    return tables


def load(vault: Path) -> dict[str, str]:
    """Return this machine's roots for `vault`, keyed by project slug.

    Args:
        vault (Path): The vault root.

    Returns:
        dict[str, str]: Slug to absolute root. Empty when nothing is recorded.
    """
    return _read_all(roots_path()).get(_vault_key(vault), {})


@contextlib.contextmanager
def _locked() -> Generator[None]:
    """Hold the roots file's write lock for a whole load, modify, and save.

    The lock is an exclusive `flock` on the state directory itself, as `registry.locked`
    does for `_system/`, so no lock file is ever created.

    Yields:
        None: Control, once no other writer holds the lock.
    """
    state = roots_path().parent
    state.mkdir(parents=True, exist_ok=True)
    fd = os.open(state, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def update(vault: Path, roots: Mapping[str, str]) -> None:
    """Record roots for `vault` on this machine, keeping every other recorded root.

    Nothing is removed, since a root this call does not name can belong to a project
    that another command is about to use. Only `remove` drops a root. The file is left
    untouched when it already holds every given root.

    Args:
        vault (Path): The vault root.
        roots (Mapping[str, str]): Slug to absolute root.

    Raises:
        RootsError: When the file cannot be read, or its directory or the file cannot be
            written.
    """
    if not roots:
        return
    path = roots_path()
    try:
        with _locked():
            tables = _read_all(path)
            table = tables.setdefault(_vault_key(vault), {})
            if all(table.get(slug) == root for slug, root in roots.items()):
                return
            table.update(roots)
            atomic.write_text(path, tomli_w.dumps(tables))
    except OSError as error:
        msg = f"{path.name} cannot be written: {error}"
        raise RootsError(msg, path=path) from error


def remove(vault: Path, slug: str) -> str | None:
    """Forget this machine's root for one of `vault`'s projects, once the project is removed.

    The file is left untouched when it records no root for `slug`.

    Args:
        vault (Path): The vault root.
        slug (str): The removed project's slug.

    Returns:
        str | None: The root that was recorded, or None when there was none.

    Raises:
        RootsError: When the file cannot be read, or its directory or the file cannot be
            written.
    """
    path = roots_path()
    try:
        with _locked():
            tables = _read_all(path)
            table = tables.get(_vault_key(vault), {})
            root = table.pop(slug, None)
            if root is None:
                return None
            if not table:
                tables.pop(_vault_key(vault), None)
            atomic.write_text(path, tomli_w.dumps(tables))
    except OSError as error:
        msg = f"{path.name} cannot be written: {error}"
        raise RootsError(msg, path=path) from error
    return root
