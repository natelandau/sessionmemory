"""Remove a retired project from the vault: its registry entry, root, and folder.

Removal runs in two steps so a caller can ask the person in between: `prepare` reads
only, refuses every case that would leave broken state on this machine, and counts what
the folder holds; `remove` deletes. The vault's git history keeps every committed file it
removes. Uncommitted edits and anything git ignores, such as `plans/`, are gone for good.

`prepare` refuses a folder it could not delete whole, so a delete rarely fails partway.
When one does, or this machine's root cannot be forgotten, the registry entry is already
gone: the leftovers belong to no project, which `doctor` reports, rather than a
registered project missing its files.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from sessionmemory.lib import field, localmd, paths, registry

if TYPE_CHECKING:
    from collections.abc import Mapping

# The vector index files the vault's `.gitignore` keeps out of history.
_INDEX_SUFFIXES = (".sqlite3", ".sqlite3-journal")


class RemovalError(Exception):
    """A removal that did not happen, or did not finish, with the lines that explain it."""

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        """Create the error.

        Args:
            message (str): The one-line reason.
            details (list[str] | None): Follow-up lines for the reader.
        """
        super().__init__(message)
        self.message = message
        self.details = details or []


class RemovalRefusedError(RemovalError):
    """A removal refused before any change, as it would break links or delete the wrong thing."""


class RemovalIncompleteError(RemovalError):
    """A folder delete that failed after the registry entry and root were removed."""


@dataclass(frozen=True)
class FileCounts:
    """How many files of each kind a project's folder holds, shown before removal."""

    learnings: int
    logs: int
    specs: int
    other: int


@dataclass(frozen=True)
class ProjectRemoval:
    """A removal that passed every check, with what it is about to delete.

    Attributes:
        slug (str): The project's slug.
        folder (Path): The project's folder in the vault.
        folder_exists (bool): Whether the folder exists.
        root (str): This machine's root for the project, or empty when none is recorded.
        root_exists (bool): Whether that root is an existing directory.
        counts (FileCounts): What the folder holds.
    """

    slug: str
    folder: Path
    folder_exists: bool
    root: str
    root_exists: bool
    counts: FileCounts


def _count_files(vault: Path, slug: str) -> FileCounts:
    learnings, logs, specs = (field.iter_pages(d) for d in paths.index_dirs(vault=vault, slug=slug))
    pages = {*learnings, *logs, *specs}
    # A vector index is derived from the pages, so it is not shown as a file the person loses.
    other = sum(
        1
        for path in paths.project_dir(vault=vault, slug=slug).rglob("*")
        if path.is_file() and path not in pages and not path.name.endswith(_INDEX_SUFFIXES)
    )
    return FileCounts(learnings=len(learnings), logs=len(logs), specs=len(specs), other=other)


def _check_checkouts(
    vault: Path, project: registry.Project, cwd: Path, projects: Mapping[str, registry.Project]
) -> None:
    """Refuse when `cwd` is in a checkout of the project or one links into its folder.

    Every git worktree holds its own links, so each one is checked, not only the root.
    """
    here = cwd.resolve()
    try:
        checkouts = localmd.worktree_roots(Path(project.root))
        for checkout in checkouts:
            if here.is_relative_to(checkout):
                msg = f"the current directory is inside {checkout}, a checkout of {project.slug!r}"
                raise RemovalRefusedError(msg, ["run the command from outside the checkout"])
        for checkout in checkouts:
            co = localmd.checkout_at(
                vault=vault, slug=project.slug, root=checkout, projects=projects
            )
            linked = [item.relpath for item in localmd.linked_entries(co)]
            if linked:
                msg = f"{checkout} has entries linked into the vault"
                raise RemovalRefusedError(
                    msg,
                    [*linked, "replace each link with a real file, then run the command again"],
                )
    except localmd.LocalMdError as error:
        raise RemovalRefusedError(error.message, error.details) from error


def _check_folder(folder: Path, cwd: Path) -> None:
    """Refuse a folder that `remove` could not delete whole, or that `cwd` sits in."""
    if folder.is_symlink():
        msg = f"{folder} is a symlink, not a folder"
        raise RemovalRefusedError(msg, ["replace it with the folder it points at"])
    if not folder.is_dir():
        return
    if cwd.resolve().is_relative_to(folder.resolve()):
        msg = f"the current directory is inside {folder}, which removal deletes"
        raise RemovalRefusedError(msg, ["run the command from outside that folder"])
    # The parent too, since the folder itself is unlinked from it last, after its contents.
    for directory in (folder.parent, *(walked for walked, _, _ in folder.walk())):
        if not os.access(directory, os.W_OK | os.X_OK):
            msg = f"{directory} is not writable, so {folder} cannot be deleted whole"
            raise RemovalRefusedError(msg, ["make it writable, then run the command again"])


def prepare(vault: Path, slug: str, cwd: Path) -> ProjectRemoval:
    """Check that a project can be removed, and gather what removal would delete.

    Reads only, so a caller can show the result and ask before calling `remove`.

    Args:
        vault (Path): The vault root.
        slug (str): The slug of the project to remove.
        cwd (Path): The directory the removal is run from.

    Returns:
        ProjectRemoval: The project and what removing it deletes.

    Raises:
        RemovalRefusedError: When the slug is not registered, `cwd` is inside a checkout
            of the project or its vault folder, a checkout has local entries linked into
            the vault, or the folder cannot be deleted whole.
    """
    projects = registry.load(vault)
    project = projects.get(slug)
    if project is None:
        msg = f"no project {slug!r} in the registry"
        raise RemovalRefusedError(msg)

    if project.root_exists:
        _check_checkouts(vault=vault, project=project, cwd=cwd, projects=projects)
    folder = paths.project_dir(vault=vault, slug=slug)
    _check_folder(folder=folder, cwd=cwd)
    folder_exists = folder.is_dir()
    return ProjectRemoval(
        slug=slug,
        folder=folder,
        folder_exists=folder_exists,
        root=project.root,
        root_exists=project.root_exists,
        counts=(
            _count_files(vault=vault, slug=slug)
            if folder_exists
            else FileCounts(learnings=0, logs=0, specs=0, other=0)
        ),
    )


def remove(vault: Path, removal: ProjectRemoval) -> None:
    """Delete the project's registry entry, this machine's root for it, and its folder.

    Args:
        vault (Path): The vault root.
        removal (ProjectRemoval): The result of `prepare`.

    Raises:
        RemovalRefusedError: When the project left the registry after `prepare`.
        RemovalIncompleteError: When the folder fails to delete, or this machine's root
            cannot be forgotten, after the registry entry is gone.
    """
    with registry.locked(vault):
        projects = registry.load(vault)
        if removal.slug not in projects:
            msg = f"no project {removal.slug!r} in the registry"
            raise RemovalRefusedError(msg, ["another command removed it first"])
        del projects[removal.slug]
        registry.save(vault=vault, projects=projects)
        # Each step left undone, as the problem and how to finish it by hand.
        leftovers: list[tuple[str, str]] = []
        try:
            registry.forget_root(vault=vault, slug=removal.slug)
        except registry.RegistryError as error:
            # A stale root only draws a `doctor` finding, so the folder is still deleted.
            leftovers.append((str(error), f"delete the {removal.slug!r} line from that file"))
        # Under the lock, so a registration of the same slug cannot land in between and
        # lose its new folder.
        if removal.folder.is_dir():
            try:
                shutil.rmtree(removal.folder)
            except OSError as error:
                problem = f"could not delete {removal.folder}: {error.strerror or error}"
                leftovers.insert(0, (problem, "delete the folder by hand"))
        if leftovers:
            (message, fix), *rest = leftovers
            details = [f"{removal.slug!r} is already out of the registry", fix]
            details.extend(line for pair in rest for line in pair)
            raise RemovalIncompleteError(message, details)
