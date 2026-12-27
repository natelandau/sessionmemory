"""Record a directory as a project in the vault registry.

Registration runs in two steps so a caller can choose the slug in between: `candidate`
asks git what the directory is and refuses anything that cannot be registered, and
`record` files it under a slug while holding the registry lock. A slug is permanent once
notes carry it, so every refusal here exists to keep a wrong one from being recorded.

An explicit slug that is already registered connects the directory to that project on
this machine, for a project another machine registered. Only an explicit slug does: a
matching directory name is no evidence that two folders are the same project.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sessionmemory.lib import config, exclusions, paths, registry
from sessionmemory.lib.gitinfo import git_context
from sessionmemory.lib.ids import slugify

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


class RegistrationError(Exception):
    """A directory or slug that registration refuses, with the lines that explain it."""

    def __init__(self, message: str, details: list[str] | None = None) -> None:
        """Create the error.

        Args:
            message (str): The one-line reason.
            details (list[str] | None): Follow-up lines for the reader.
        """
        super().__init__(message)
        self.message = message
        self.details = details or []


@dataclass(frozen=True)
class Candidate:
    """A directory git has vouched for as registrable, keyed as it would be resolved."""

    root: Path
    remotes: tuple[str, ...]


@dataclass(frozen=True)
class Registered:
    """The slug a directory was filed under, and the project it sits inside, if any.

    `connected` is True when the directory joined a project already in the registry
    rather than adding one.
    """

    slug: str
    enclosing: registry.Project | None
    connected: bool = False


def candidate(target: Path) -> Candidate:
    """Ask git what `target` is, refusing a directory that cannot be registered.

    Args:
        target (Path): The directory to register.

    Returns:
        Candidate: The root and remotes the directory would be filed under.

    Raises:
        RegistrationError: When the target is not an existing directory, git could not
            tell whether it is a repository, it is a bare repository, the person
            excluded it, or the exclude list has a fault.
    """
    # A mistyped --cwd is the one accident registration must not accept.
    if not target.is_dir():
        msg = f"{target} is not a directory"
        raise RegistrationError(msg, ["--cwd takes a directory that exists"])

    context = git_context(target)

    # An entry recorded while git was unavailable stays wrong once git works again: a
    # repository would be filed as a plain directory, with no remote and the wrong root.
    if not context.git_answered:
        msg = f"cannot tell whether {target} is a git repository"
        raise RegistrationError(
            msg,
            [
                "git did not answer: it may be missing, or it may refuse this directory",
                "fix that first, since a slug is permanent once notes carry it",
            ],
        )

    # A bare repository has no working tree, so no working directory belongs to it and
    # nothing filed under it could ever be resolved back.
    if context.is_bare:
        msg = f"{target} is a bare repository"
        raise RegistrationError(msg, ["register a working checkout instead"])

    excluded = exclusions.load()
    entry = excluded.match(target=target, repo_root=context.repo_root)
    if entry is not None:
        raise RegistrationError(exclusions.excluded_message(target=target, entry=entry))
    # A faulty entry can be the one meant to cover this folder, and nothing can tell.
    if excluded.problems:
        msg = f"no folder can be registered until {config.CONFIG_FILE} is corrected"
        raise RegistrationError(msg, list(excluded.problems))

    # A directory outside git has no remote and no repository root, so the directory
    # itself is the only key it can be registered and resolved under.
    return Candidate(root=context.repo_root or target, remotes=context.remotes)


def as_slug(text: str) -> str | None:
    """Return `text` slugified, or None when nothing in it survives.

    Args:
        text (str): Any name.

    Returns:
        str | None: The slug, which equals `text` only when `text` is already one.
    """
    try:
        return slugify(text)
    except ValueError:
        return None


def check_slug(slug: str) -> None:
    """Refuse an explicit slug that is not already the form the vault files projects under.

    An explicit value is rejected rather than quietly corrected: a caller that asked
    for one slug must not silently end up with another, and the slug becomes a
    directory name under `projects/`, so anything outside the slug alphabet is either a
    path escape or a name that will not match its own notes.

    Args:
        slug (str): The slug the caller asked for.

    Raises:
        RegistrationError: When the value is blank or is not its own slugification.
    """
    if not slug.strip():
        msg = "--slug must not be empty"
        raise RegistrationError(msg)
    normalized = as_slug(slug)
    if normalized != slug:
        msg = "--slug must be lowercase letters, digits, and hyphens"
        raise RegistrationError(
            msg,
            [f"try: --slug {normalized}"] if normalized else [],
        )


def derive_slug(found: Candidate) -> str:
    """Slugify the best name available for a project the caller did not name.

    A remote or directory name has no caller to surprise, so unlike an explicit slug it
    is slugified: `My.Repo` becomes `my-repo`. A remote is preferred over the directory
    name because a checkout can be renamed or cloned into a differently named directory
    while the remote stays put, and the directory name is the only source a project
    outside git has.

    Args:
        found (Candidate): The directory being registered.

    Returns:
        str: The slug to register under.

    Raises:
        RegistrationError: When neither the remote nor the directory name yields a slug.
    """
    remote_names = (remote.rstrip("/").rsplit("/", 1)[-1] for remote in found.remotes)
    for name in (next(filter(None, remote_names), None), found.root.name):
        slug = as_slug(name) if name else None
        if slug is not None:
            return slug
    msg = f"cannot derive a slug from {found.root.name or str(found.root)!r}"
    raise RegistrationError(
        msg,
        ["name it explicitly, for example: --slug my-project"],
    )


def existing(projects: dict[str, registry.Project], found: Candidate) -> registry.Project | None:
    """Return the project `found` is already registered as, if any.

    Args:
        projects (dict[str, registry.Project]): The loaded registry.
        found (Candidate): The directory being registered.

    Returns:
        registry.Project | None: The matching entry, or None.
    """
    return registry.find_by_remote(projects, found.remotes) or registry.find_by_root(
        projects, str(found.root)
    )


def connect_hint(
    projects: Mapping[str, registry.Project], slug: str, found: Candidate
) -> str | None:
    """Name the command that connects `found` to `slug`, when that could be the intent.

    A taken slug whose project has no checkout on this machine is most likely the same
    project, registered on another machine. The command names the directory, so it
    connects the right one wherever it is run.

    Args:
        projects (Mapping[str, registry.Project]): The loaded registry.
        slug (str): The slug that is taken.
        found (Candidate): The directory being registered.

    Returns:
        str | None: The hint line, or None when the slug is free, its project is here, or
            connecting would be refused for its remotes.
    """
    project = projects.get(slug)
    if project is None or project.root_exists or _remotes_conflict(project=project, found=found):
        return None
    return (
        f"if this folder is {slug!r} on another machine, "
        f"run: sessionmemory project register --slug {slug} --cwd {shlex.quote(str(found.root))}"
    )


def _remotes_conflict(project: registry.Project, found: Candidate) -> bool:
    # A shared remote would have matched as already registered, so two non-empty remote
    # lists here never overlap.
    return bool(found.remotes and project.remotes)


def _connect(vault: Path, project: registry.Project, found: Candidate) -> None:
    """Record `found` as this machine's root for an existing project.

    Raises:
        RegistrationError: When this machine already has the project, or the directory's
            remotes and the project's share none.
    """
    if project.root_exists:
        msg = f"{project.slug!r} already has a root on this machine: {project.root}"
        raise RegistrationError(msg)
    if _remotes_conflict(project=project, found=found):
        msg = f"{project.slug!r} has other remotes: {', '.join(project.remotes)}"
        raise RegistrationError(msg)
    registry.record_roots(vault=vault, recorded={project.slug: str(found.root)})


def _create_folders(vault: Path, slug: str) -> None:
    # Created at registration rather than on the first page write because the plugin's
    # sweep runs inside the folder, and a project's first sweep writes its first page.
    # A connected project needs them too: git does not carry an empty folder between
    # machines.
    for name in paths.FIELD_DIRS:
        (paths.project_dir(vault, slug) / name).mkdir(parents=True, exist_ok=True)


def record(vault: Path, found: Candidate, slug: str | None) -> Registered:
    """File `found` in the registry and create the project's folders.

    Args:
        vault (Path): The vault root.
        found (Candidate): The directory to register.
        slug (str | None): The slug to use, or None to derive one.

    Returns:
        Registered: The slug used and any project the directory sits inside.

    Raises:
        RegistrationError: When the directory is already registered, a derived slug is
            taken, or an explicit slug's project cannot be connected here.
    """
    # Held from load to save, so a registration racing this one cannot be lost.
    with registry.locked(vault):
        projects = registry.load(vault)
        already = existing(projects, found)
        if already is not None:
            msg = f"already registered as {already.slug!r}"
            raise RegistrationError(msg)

        # Read before the new entry is inserted, or it would match itself.
        enclosing = registry.find_by_path_prefix(projects, str(found.root))
        if slug is not None and slug in projects:
            _connect(vault=vault, project=projects[slug], found=found)
            _create_folders(vault=vault, slug=slug)
            return Registered(slug=slug, enclosing=enclosing, connected=True)

        chosen = slug if slug is not None else derive_slug(found)
        if chosen in projects:
            msg = f"slug {chosen!r} is already in use; pass --slug"
            hint = connect_hint(projects=projects, slug=chosen, found=found)
            raise RegistrationError(msg, [hint] if hint else [])
        projects[chosen] = registry.Project(
            slug=chosen, remotes=found.remotes, root=str(found.root)
        )
        registry.save(vault, projects)

    _create_folders(vault=vault, slug=chosen)
    return Registered(slug=chosen, enclosing=enclosing)
