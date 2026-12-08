"""The map from a checkout on disk to a project slug in the vault.

`registry.toml` is shared by every machine that syncs the vault, so it holds only what
is true everywhere: each slug's remotes and review date. Where a project's checkout sits
is true on one machine only, so `load` fills `Project.root` from `lib/roots.py` and
`save` writes it there. A `root` key left in `registry.toml` by an older version moves to
this machine when its directory exists here, and the next save drops it.

A project's remotes are recorded at registration and grow afterwards: a project often
gets its remote after it is registered, and `add_remotes` adds any remote a checkout has
that the entry lacks. Remotes are never removed, since another machine can still use one.

Remotes are the primary key because they survive a repository being moved or cloned
again, which a filesystem path does not. Normalization strips everything that varies
between equivalent spellings of one URL: scheme, credentials, port, trailing `.git`,
and case. The port strip is anchored to the host segment (before the first `/`) so a
path that happens to contain a colon followed by digits is never mistaken for one.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import os
import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

import tomli_w

from sessionmemory.lib import atomic, ids, roots
from sessionmemory.lib.paths import SYSTEM_DIR

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping

REGISTRY_FILE = "registry.toml"

_SCHEME = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_SCP_LIKE = re.compile(r"^(?:[^@/]+@)?([^:/]+):(.+)$")
_CREDENTIALS = re.compile(r"^[^@/]+@")
_PORT = re.compile(r":\d+$")


class RegistryError(ValueError):
    """Raised when registry.toml cannot be read, whether from a syntax error or a malformed shape.

    A single exception for both failure modes lets callers report a hand-edited file's
    problems to the user without risking that a genuine bug elsewhere (which would
    raise some other exception type) gets misreported as "your file is broken".
    """

    def __init__(self, message: str, path: Path | None = None) -> None:
        """Create the error.

        Args:
            message (str): What is wrong.
            path (Path | None): The file at fault, or None for `registry.toml`.
        """
        super().__init__(message)
        self.path = path


@dataclass(frozen=True)
class Project:
    """One registered project."""

    slug: str
    remotes: tuple[str, ...]
    root: str
    reviewed: str = ""

    @property
    def root_exists(self) -> bool:
        """Whether this machine has the project's checkout, so its root can be used."""
        return is_usable_root(self.root)


def is_usable_root(root: str) -> bool:
    """Report whether `root` names a checkout on this machine.

    A relative root is never usable: resolving it would measure it from wherever the
    process happens to be running.

    Args:
        root (str): A stored root, possibly empty.

    Returns:
        bool: True for an absolute path to an existing directory.
    """
    return bool(root) and Path(root).is_absolute() and Path(root).is_dir()


def normalize_remote(url: str) -> str:
    """Reduce a git remote URL to a stable comparison key.

    Args:
        url (str): A remote URL in any of git's supported spellings.

    Returns:
        str: The normalized `host/path` key, lowercased and without a `.git` suffix.
    """
    candidate = url.strip()

    if _SCHEME.match(candidate):
        candidate = _SCHEME.sub("", candidate, count=1)
    else:
        scp = _SCP_LIKE.match(candidate)
        if scp:
            candidate = f"{scp.group(1)}/{scp.group(2)}"

    candidate = _CREDENTIALS.sub("", candidate, count=1)

    # Strip a port only from the host segment, so a path that happens to
    # contain ":digits" past the first slash is never mistaken for one.
    host, sep, rest = candidate.partition("/")
    host = _PORT.sub("", host, count=1)
    candidate = f"{host}{sep}{rest}"

    candidate = candidate.removesuffix(".git").strip("/")

    return candidate.lower()


def _string_tuple(entry: dict[str, object], key: str, slug: str) -> tuple[str, ...]:
    """Read an optional list-of-strings field from a raw registry entry.

    Args:
        entry (dict[str, object]): The raw table for one registry entry.
        key (str): The field name to read.
        slug (str): The entry's project slug, for error messages.

    Returns:
        tuple[str, ...]: The field's values, or an empty tuple when absent.

    Raises:
        RegistryError: If the field is present but is not a list of strings.
    """
    value = entry.get(key, [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        msg = f"registry entry {slug!r} has a malformed {key!r} field"
        raise RegistryError(msg)
    return tuple(value)


def _reviewed(value: object) -> str:
    """Read a registry entry's review date as `YYYY-MM-DD`, or empty for never reviewed.

    A hand-edited `reviewed = 2026-08-01` is TOML's own date type, and refusing it would
    fail every command for every project. Any other value only costs a review nudge, so
    it reads as never reviewed rather than as a broken registry.

    Args:
        value (object): The raw `reviewed` value from the entry.

    Returns:
        str: The review date, or an empty string.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    return ""


def _checked_entry(slug: str, entry: object) -> str:
    """Refuse a registry entry whose shape `save` would never write.

    Args:
        slug (str): The entry's key.
        entry (object): The raw value under that key.

    Returns:
        str: The entry's legacy `root`, or an empty string when it has none.

    Raises:
        RegistryError: When the entry is not a table, its slug is not a valid project
            slug, or its `root` is not a string.
    """
    if not isinstance(entry, dict):
        msg = f"registry entry {slug!r} must be a table, got {type(entry).__name__}"
        raise RegistryError(msg)

    try:
        slug_shaped = slug == ids.slugify(slug)
    except ValueError:
        slug_shaped = False
    if not slug_shaped:
        # A slug names a directory under projects/, so one that survives no
        # slugification, or slugifies to something else, could otherwise walk
        # a project's files outside the vault.
        msg = f"registry entry {slug!r} is not a valid project slug"
        raise RegistryError(msg)

    legacy_root = entry.get("root", "")
    if not isinstance(legacy_root, str):
        msg = f"registry entry {slug!r} has a malformed 'root' field"
        raise RegistryError(msg)
    return legacy_root


def record_roots(vault: Path, recorded: Mapping[str, str]) -> None:
    """Record this machine's roots for `vault`, so every caller reports a failure alike.

    Args:
        vault (Path): The vault root.
        recorded (Mapping[str, str]): Slug to absolute root.

    Raises:
        RegistryError: When the roots file cannot be read or written, naming that file.
    """
    try:
        roots.update(vault=vault, roots=recorded)
    except roots.RootsError as error:
        raise RegistryError(str(error), path=error.path) from error


def forget_root(vault: Path, slug: str) -> None:
    """Drop this machine's root for a removed project, reporting a failure as `record_roots` does.

    Args:
        vault (Path): The vault root.
        slug (str): The removed project's slug.

    Raises:
        RegistryError: When the roots file cannot be read or written, naming that file.
    """
    try:
        roots.remove(vault=vault, slug=slug)
    except roots.RootsError as error:
        raise RegistryError(str(error), path=error.path) from error


def load(vault: Path) -> dict[str, Project]:
    """Read the registry.

    Args:
        vault (Path): The vault root.

    Returns:
        dict[str, Project]: Projects keyed by slug. Empty when the file is absent.

    Raises:
        RegistryError: If the file is not valid TOML, the top-level `projects` table
            is malformed, a registry entry is not a table, one of its fields has
            the wrong type, or this machine's roots file cannot be read or written.
    """
    try:
        recorded = roots.load(vault)
    except roots.RootsError as error:
        raise RegistryError(str(error), path=error.path) from error

    path = vault / SYSTEM_DIR / REGISTRY_FILE
    if not path.is_file():
        return {}

    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as error:
        msg = f"registry is not valid TOML: {error}"
        raise RegistryError(msg) from error

    raw_projects = raw.get("projects", {})
    if not isinstance(raw_projects, dict):
        msg = f"registry 'projects' must be a table, got {type(raw_projects).__name__}"
        raise RegistryError(msg)

    projects: dict[str, Project] = {}
    migrated: dict[str, str] = {}
    for slug, entry in raw_projects.items():
        legacy_root = _checked_entry(slug, entry)
        root = recorded.get(slug, "")
        if not root and is_usable_root(legacy_root):
            root = migrated[slug] = legacy_root

        projects[slug] = Project(
            slug=slug,
            remotes=_string_tuple(entry, "remotes", slug),
            root=root,
            reviewed=_reviewed(entry.get("reviewed", "")),
        )
    record_roots(vault=vault, recorded=migrated)
    return projects


def save(vault: Path, projects: Mapping[str, Project]) -> None:
    """Write the registry, replacing whatever was there, and this machine's roots.

    Each non-empty root goes to this machine's roots file, never to `registry.toml`. The
    write is atomic. A slug is permanent once notes carry it, and this file is the
    only record of which slug a project's existing notes were filed under, so a write
    interrupted partway through has to leave the previous mapping intact.

    Args:
        vault (Path): The vault root.
        projects (Mapping[str, Project]): Projects keyed by slug.

    Raises:
        RegistryError: When this machine's roots file cannot be read or written.
    """
    path = vault / SYSTEM_DIR / REGISTRY_FILE

    document = {
        "projects": {
            slug: {
                "remotes": list(project.remotes),
                **({"reviewed": project.reviewed} if project.reviewed else {}),
            }
            for slug, project in sorted(projects.items())
        }
    }
    atomic.write_text(path, tomli_w.dumps(document))
    record_roots(
        vault=vault,
        recorded={slug: project.root for slug, project in projects.items() if project.root},
    )


@contextlib.contextmanager
def locked(vault: Path) -> Generator[None]:
    """Hold the registry's write lock for a whole load, modify, and save.

    Every writer rewrites the one shared file from what it loaded, so two writers
    interleaving would each save a registry missing the other's entry. The lock is an
    exclusive `flock` on a descriptor for the `_system/` directory itself, so no lock
    file is ever created, and the kernel drops it when the holder exits however it exits.

    Args:
        vault (Path): The vault root.

    Yields:
        None: Control, once no other writer holds the lock.
    """
    system = vault / SYSTEM_DIR
    system.mkdir(parents=True, exist_ok=True)
    fd = os.open(system, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def mark_reviewed(vault: Path, slug: str, day: str) -> None:
    """Record the day a project's learnings were last reviewed.

    Args:
        vault (Path): The vault root.
        slug (str): The registered project.
        day (str): The review date as `YYYY-MM-DD`.

    Raises:
        RegistryError: If the slug is not registered.
    """
    with locked(vault):
        projects = load(vault)
        if slug not in projects:
            msg = f"project {slug!r} is not registered"
            raise RegistryError(msg)
        save(vault, {**projects, slug: replace(projects[slug], reviewed=day)})


@dataclass(frozen=True)
class OwnedRemote:
    """A checkout remote that another project's registry entry lists.

    Attributes:
        remote (str): The normalized remote.
        owner (str): The slug of the project that lists it.
    """

    remote: str
    owner: str


@dataclass(frozen=True)
class UnlistedRemotes:
    """A checkout's remotes that its project's registry entry does not list.

    Attributes:
        addable (tuple[str, ...]): Remotes no project lists, safe to add to the entry.
        owned_elsewhere (tuple[OwnedRemote, ...]): Remotes another project lists.
        unconfirmed (tuple[str, ...]): Remotes no project lists, held back because the
            entry lists remotes and the checkout shares none of them.
    """

    addable: tuple[str, ...]
    owned_elsewhere: tuple[OwnedRemote, ...]
    unconfirmed: tuple[str, ...]


def unlisted_remotes(
    projects: Mapping[str, Project], slug: str, remotes: Iterable[str]
) -> UnlistedRemotes:
    """Compare a checkout's remotes with its project's entry, to learn what to add.

    A remote another project lists is never offered for adding, since a remote is how a
    project is found and two owners would make that lookup ambiguous. When the entry
    lists remotes and the checkout shares none of them, nothing shows the checkout is the
    same repository: a different repository cloned into the project's old folder looks
    exactly like this. Its remotes are held back as unconfirmed for the person to decide,
    at the cost of a repository whose only remote moved to another host.

    Args:
        projects (Mapping[str, Project]): The loaded registry.
        slug (str): The project the checkout belongs to.
        remotes (Iterable[str]): The checkout's normalized remotes.

    Returns:
        UnlistedRemotes: The remotes the entry lacks, split by whether they can be added.
    """
    owners = {
        remote: other.slug
        for other in projects.values()
        if other.slug != slug
        for remote in other.remotes
    }
    listed = set(projects[slug].remotes)
    checkout = tuple(dict.fromkeys(remotes))
    unlisted = [remote for remote in checkout if remote not in listed]
    free = tuple(remote for remote in unlisted if remote not in owners)
    confirmed = not listed or not listed.isdisjoint(checkout)
    return UnlistedRemotes(
        addable=free if confirmed else (),
        unconfirmed=() if confirmed else free,
        owned_elsewhere=tuple(
            OwnedRemote(remote=remote, owner=owners[remote])
            for remote in unlisted
            if remote in owners
        ),
    )


def add_remotes(vault: Path, slug: str, remotes: Iterable[str]) -> tuple[str, ...]:
    """Add the remotes a checkout has and its project's entry lacks.

    Call it whenever a checkout's remotes are known, so a remote added after registration
    lets a clone on another machine find the project. Existing remotes are never removed,
    since another machine's checkout can still use them. The registry is written only
    when something is added.

    Args:
        vault (Path): The vault root.
        slug (str): The registered project.
        remotes (Iterable[str]): The checkout's normalized remotes.

    Returns:
        tuple[str, ...]: The remotes added, empty when the entry already listed them all.

    Raises:
        RegistryError: If the slug is not registered.
    """
    wanted = tuple(remotes)
    # Compared again under the lock, since another process can add the same remotes
    # between the caller's read and this one.
    with locked(vault):
        projects = load(vault)
        if slug not in projects:
            msg = f"project {slug!r} is not registered"
            raise RegistryError(msg)
        added = unlisted_remotes(projects=projects, slug=slug, remotes=wanted).addable
        if added:
            project = projects[slug]
            save(
                vault=vault,
                projects={**projects, slug: replace(project, remotes=project.remotes + added)},
            )
    return added


def find_by_remote(projects: Mapping[str, Project], remotes: Iterable[str]) -> Project | None:
    """Return the project sharing any remote with `remotes`.

    Args:
        projects (Mapping[str, Project]): The loaded registry.
        remotes (Iterable[str]): Normalized remote keys from the current checkout.

    Returns:
        Project | None: The matching project, or None.
    """
    wanted = set(remotes)
    for project in projects.values():
        if wanted & set(project.remotes):
            return project
    return None


def find_by_root(projects: Mapping[str, Project], root: str) -> Project | None:
    """Return the project whose recorded repository root equals `root`.

    Both sides are resolved before comparison, so a symlinked path (`/tmp` on macOS,
    for instance) matches a registry entry regardless of which spelling either side
    happens to use. A stored root that is not absolute is skipped rather than resolved,
    since resolving it would measure it from wherever the process happens to be running,
    which would make the answer depend on the caller's working directory.

    Args:
        projects (Mapping[str, Project]): The loaded registry.
        root (str): An absolute repository root.

    Returns:
        Project | None: The matching project, or None.
    """
    if not root:
        return None

    target = Path(root).resolve()
    for project in projects.values():
        if not project.root or not Path(project.root).is_absolute():
            continue
        if Path(project.root).resolve() == target:
            return project
    return None


def find_by_path_prefix(projects: Mapping[str, Project], path: str) -> Project | None:
    """Return the registered project containing `path`, preferring the deepest root.

    This is what resolves a directory anywhere inside a project whose root is the only
    key it has, such as a project that is not a git repository. It is a broad key, and
    `resolve` documents the narrow conditions under which it applies one. Both sides are
    resolved before comparison for the same reason `find_by_root` does it, and a stored
    root that is not absolute is skipped rather than resolved, since resolving it would
    measure it from wherever the process happens to be running. The deepest matching root
    wins, so a project nested inside another resolves as the inner one. Ties, which only a
    hand-edited registry can produce, break on slug order to keep the answer stable across
    runs.

    Args:
        projects (Mapping[str, Project]): The loaded registry.
        path (str): An absolute directory.

    Returns:
        Project | None: The innermost project containing `path`, or None.
    """
    if not path:
        return None

    target = Path(path).resolve()
    best: Project | None = None
    best_depth = -1
    for project in sorted(projects.values(), key=lambda candidate: candidate.slug):
        if not project.root or not Path(project.root).is_absolute():
            continue
        root = Path(project.root).resolve()
        if not target.is_relative_to(root):
            continue
        depth = len(root.parts)
        if depth > best_depth:
            best = project
            best_depth = depth
    return best


def find_under_root(projects: Mapping[str, Project], root: str, exclude: str) -> tuple[Path, ...]:
    """Return the roots of other projects strictly inside `root`, each its own project.

    The reverse of `find_by_path_prefix`, with the same rules: both sides are resolved,
    and a stored root that is not absolute is skipped.

    Args:
        projects (Mapping[str, Project]): The loaded registry.
        root (str): An absolute directory.
        exclude (str): The slug of the project registered at `root`.

    Returns:
        tuple[Path, ...]: The resolved roots, sorted, none equal to `root`.
    """
    top = Path(root).resolve()
    found = {
        Path(project.root).resolve()
        for slug, project in projects.items()
        if slug != exclude and project.root and Path(project.root).is_absolute()
    }
    return tuple(sorted(child for child in found if child != top and child.is_relative_to(top)))
