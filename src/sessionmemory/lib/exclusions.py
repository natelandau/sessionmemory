"""The folders a person has told sessionmemory to leave alone.

The list lives in the settings file on each machine, never in the vault: a path is true
on one machine only, and the vault syncs to a remote, so a list there would publish the
folders it exists to protect.

Every fault in the list is kept as a problem instead of being dropped, because a mistyped
entry would otherwise let a private repository be registered with nothing reported.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sessionmemory.lib import config

EXCLUDE_KEY = "[projects] exclude"
SUBFOLDERS_NAME = "**"
# `[` is left out, since it is common in real folder names.
WILDCARDS = "*?"


class InvalidEntryError(ValueError):
    """An entry in the list that names no folder, with the reason as its message."""


@dataclass(frozen=True)
class Exclusion:
    """One folder on the list, with `entry` holding the text as the person typed it."""

    entry: str
    path: Path
    includes_subfolders: bool

    def covers(self, folder: Path) -> bool:
        """Report whether this entry names `folder`, or a parent of it when it covers a tree.

        Args:
            folder (Path): A resolved folder.

        Returns:
            bool: True when a session in `folder` is excluded by this entry.
        """
        candidates = (folder, *folder.parents) if self.includes_subfolders else (folder,)
        return any(_is_same_folder(first=self.path, second=candidate) for candidate in candidates)


@dataclass(frozen=True)
class Exclusions:
    """The usable entries on the list, and one line for each fault found in it."""

    entries: tuple[Exclusion, ...]
    problems: tuple[str, ...]

    def match(self, target: Path, repo_root: Path | None) -> str | None:
        """Return the entry that excludes a session opened in `target`, or None.

        Args:
            target (Path): The directory the session is in.
            repo_root (Path | None): The main checkout of its repository, so an entry
                naming a repository covers its subfolders and worktrees.

        Returns:
            str | None: The first matching entry as typed, or None.
        """
        folders = [folder.resolve() for folder in (target, repo_root) if folder is not None]
        for exclusion in self.entries:
            if any(exclusion.covers(folder) for folder in folders):
                return exclusion.entry
        return None


def excluded_by_text(entry: str) -> str:
    """Name an entry and where it is, for a sentence that already names the folder.

    Args:
        entry (str): The matching entry as typed.

    Returns:
        str: A phrase starting with "excluded by".
    """
    return f"excluded by {entry!r} in {EXCLUDE_KEY} of {config.CONFIG_FILE}"


def excluded_message(target: Path, entry: str) -> str:
    """Say which entry excludes a folder, so the person knows what to change.

    Args:
        target (Path): The excluded folder.
        entry (str): The matching entry as typed.

    Returns:
        str: One line naming the folder, the entry, and the file that holds it.
    """
    return f"{target} is {excluded_by_text(entry)}"


def _is_same_folder(first: Path, second: Path) -> bool:
    # Compares the folders rather than their names, since a case-insensitive file system
    # resolves two spellings of one folder to two different paths.
    # The paths alone settle it for a folder that no longer exists.
    if first.resolve() == second:
        return True
    try:
        return first.samefile(second)
    except OSError:
        return False


def _parse(entry: object) -> Exclusion:
    if not isinstance(entry, str):
        msg = "is not a string"
        raise InvalidEntryError(msg)
    if "\0" in entry:
        msg = "holds a null character"
        raise InvalidEntryError(msg)
    path = Path(entry)
    includes_subfolders = path.name == SUBFOLDERS_NAME
    if includes_subfolders:
        path = path.parent
    if any(wildcard in str(path) for wildcard in WILDCARDS):
        msg = f"can use a wildcard only as a final /{SUBFOLDERS_NAME}"
        raise InvalidEntryError(msg)
    try:
        path = path.expanduser()
    except RuntimeError as error:
        msg = "names a user with no home folder"
        raise InvalidEntryError(msg) from error
    if not path.is_absolute():
        msg = "is not an absolute path"
        raise InvalidEntryError(msg)
    return Exclusion(entry=entry, path=path, includes_subfolders=includes_subfolders)


def load() -> Exclusions:
    """Read the list from the settings file, keeping every fault as a problem.

    Returns:
        Exclusions: The usable entries and the faults, both empty when there is no list.
    """
    try:
        projects = config.read_config_file().get("projects", {})
    except config.VaultNotConfiguredError as error:
        return Exclusions(entries=(), problems=(str(error),))
    if not isinstance(projects, dict):
        problem = f"{config.CONFIG_FILE}: projects is not a table: {projects!r}"
        return Exclusions(entries=(), problems=(problem,))
    listed = projects.get("exclude", [])
    if not isinstance(listed, list):
        problem = f"{config.CONFIG_FILE}: {EXCLUDE_KEY} is not a list: {listed!r}"
        return Exclusions(entries=(), problems=(problem,))

    entries: list[Exclusion] = []
    problems: list[str] = []
    for entry in listed:
        try:
            entries.append(_parse(entry))
        except InvalidEntryError as error:
            problems.append(f"{config.CONFIG_FILE}: {EXCLUDE_KEY} entry {entry!r} {error}")
    return Exclusions(entries=tuple(entries), problems=tuple(problems))
