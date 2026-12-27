"""Answer "which project am I in".

Three keys are tried in order and the first hit wins: the normalized git remote, the
repository root, then a longest-prefix match of `cwd` against every registered root.

The third key applies only where git has positively ruled out a repository. A git
repository is its own project boundary, so an unregistered one is unregistered rather
than absorbed by whichever directory happens to contain it. Letting the path walk run
inside a repository would file a fresh checkout's notes under its parent directory's
project with nothing reported, and a slug is permanent once notes carry it. The same
reasoning bars the walk when git could not answer, since an unanswered question is not
an answer of "no repository", and when the repository is bare, since it has no working
tree for a working directory to belong to.

A worktree always resolves to its parent project, because the repository root comes from
`--git-common-dir`.

A remote match is how a project registered on another machine is first met here, so when
this machine has no usable root for it, the repository root is recorded as this
machine's root. That write touches only the machine-local roots file.

Whatever key matched, a checkout remote the project's entry lacks is added to the
registry, since a project often gets its remote after it is registered and a clone on
another machine finds the project only by remote. `registry.unlisted_remotes` decides
which remotes are safe to add; a checkout that shares none of the entry's remotes adds
nothing, and `doctor` reports it. This is the one write `resolve` makes
to the vault, and it happens only when a remote is missing. A failed save is reported in
the result rather than raised, so the command that asked still runs.

A folder on the person's exclude list still resolves, so its pages can be read by hand
before the project is removed. It records no root and adds no remote, since a remote
would publish the excluded repository's address through the synced registry. A fault in
the list holds these writes back for every folder.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from sessionmemory.lib import exclusions, registry
from sessionmemory.lib.gitinfo import git_context

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

MatchKey = Literal["remote", "root", "path"]


@dataclass(frozen=True)
class Resolution:
    """Which project a working directory belongs to, and which key matched it, if any.

    `remotes` are the checkout's own normalized git remotes, registered or not, since a
    remote is what identifies a repository as the same project on every machine.
    `remotes_not_saved` is a message for the person when the project's new remotes could
    not be written to the registry, and empty otherwise.
    `excluded_by` is the exclude-list entry that covers the directory, registered or not,
    and `exclude_problems` holds one line for each fault in that list.
    """

    slug: str | None
    registered: bool
    project: registry.Project | None
    repo_root: Path | None
    worktree_root: Path | None
    is_worktree: bool
    matched_by: MatchKey | None = None
    remotes: tuple[str, ...] = ()
    remotes_not_saved: str = ""
    excluded_by: str | None = None
    exclude_problems: tuple[str, ...] = ()


def resolve(vault: Path, cwd: Path) -> Resolution:
    """Map a working directory to a registered project.

    Args:
        vault (Path): The vault root.
        cwd (Path): The directory to resolve.

    Returns:
        Resolution: The match, or an unregistered result carrying what git did know.
    """
    context = git_context(cwd)
    projects = registry.load(vault)
    excluded = exclusions.load()
    excluded_by = excluded.match(target=cwd, repo_root=context.repo_root)
    # A faulty entry can be the one meant to cover this checkout.
    can_record = excluded_by is None and not excluded.problems

    found = registry.find_by_remote(projects, context.remotes)
    matched_by: MatchKey | None = "remote" if found is not None else None
    if found is not None and not found.root_exists and context.repo_root is not None:
        if can_record:
            registry.record_roots(vault=vault, recorded={found.slug: str(context.repo_root)})
        found = replace(found, root=str(context.repo_root))

    if found is None and context.repo_root is not None:
        found = registry.find_by_root(projects, str(context.repo_root))
        matched_by = "root" if found is not None else None

    if found is None and context.repo_root is None and context.git_answered and not context.is_bare:
        found = registry.find_by_path_prefix(projects, str(cwd.resolve()))
        matched_by = "path" if found is not None else None

    if found is None:
        return Resolution(
            slug=None,
            registered=False,
            project=None,
            repo_root=context.repo_root,
            worktree_root=context.worktree_root,
            is_worktree=context.is_worktree,
            remotes=tuple(context.remotes),
            excluded_by=excluded_by,
            exclude_problems=excluded.problems,
        )

    remotes_not_saved = ""
    if can_record:
        found, remotes_not_saved = _add_new_remotes(
            vault=vault, projects=projects, found=found, remotes=context.remotes
        )
    return Resolution(
        slug=found.slug,
        registered=True,
        project=found,
        repo_root=context.repo_root,
        worktree_root=context.worktree_root,
        is_worktree=context.is_worktree,
        matched_by=matched_by,
        remotes=tuple(context.remotes),
        remotes_not_saved=remotes_not_saved,
        excluded_by=excluded_by,
        exclude_problems=excluded.problems,
    )


def _add_new_remotes(
    vault: Path,
    projects: dict[str, registry.Project],
    found: registry.Project,
    remotes: Iterable[str],
) -> tuple[registry.Project, str]:
    """Add the checkout's remotes that `found`'s entry lacks, without failing the caller.

    Returns:
        tuple[registry.Project, str]: The project with its added remotes, and a message
            for the person when they could not be saved, else an empty string.
    """
    checkout_remotes = tuple(remotes)
    addable = registry.unlisted_remotes(
        projects=projects, slug=found.slug, remotes=checkout_remotes
    ).addable
    if not addable:
        return found, ""
    try:
        # The whole set, since the check under the lock needs the remotes the entry shares.
        registry.add_remotes(vault=vault, slug=found.slug, remotes=checkout_remotes)
    # The person asked which project this is, which is answered whether or not the save works.
    except (OSError, registry.RegistryError) as error:
        return found, (
            f"could not add remotes {', '.join(addable)} to project {found.slug!r} "
            f"in registry.toml: {error}"
        )
    # Every addable remote is listed now, whether this call or a concurrent one saved it.
    return replace(found, remotes=found.remotes + addable), ""
