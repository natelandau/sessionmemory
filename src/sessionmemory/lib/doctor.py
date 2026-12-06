"""The things that can be wrong with a vault, stated without severity.

Every check is a suggestion. The article's argument holds: an irrelevant or imperfect
page is never surfaced by semantic search, so nothing here fails a build. There is no
repair, because repair is what grew to three hundred lines last time.
"""

from __future__ import annotations

import hashlib
import re
import shlex
import sqlite3
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal, get_args

from sessionmemory.lib import (
    backlog,
    changes,
    commits,
    field,
    fieldindex,
    gitinfo,
    localdeclined,
    localmanifest,
    localmd,
    localtree,
    machinepaths,
    paths,
    registry,
    roots,
    specs,
)
from sessionmemory.lib.frontmatter import (
    FrontmatterError,
    MissingFrontmatterError,
    parse,
    unquoted_datetime_keys,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from sessionmemory.lib.embed import Embedder

CheckName = Literal[
    "filename",
    "size",
    "frontmatter",
    "datetime",
    "project",
    "registry",
    "backlog",
    "reference",
    "spec",
    "commits",
    "index",
    "local",
    "doctor",
]
CHECK_NAMES: tuple[CheckName, ...] = get_args(CheckName)


@dataclass(frozen=True)
class Finding:
    """One thing a check found.

    Attributes:
        check (CheckName): The check that found it.
        path (str): The file or folder concerned, the slug for the `project` check, or
            empty when nothing on disk is named.
        message (str): What is wrong, and the fix when there is one.
        project (str): The slug of the project it concerns, or empty for the vault itself.
    """

    check: CheckName
    path: str
    message: str
    project: str = ""


def nonconformant_names(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a markdown file in a field or `specs/` whose name breaks the filename rule.

    Such a file is never indexed, so it is never searched, and a spec is never counted.
    """
    return [
        Finding(
            "filename",
            str(path),
            "not lowercase ascii letters, digits, and hyphens",
            project=directory.parent.name,
        )
        for directory in paths.iter_index_dirs(vault)
        for path in sorted(directory.glob("*.md"))
        if path.is_file() and not field.is_debris(path.name) and not field.is_page_name(path.name)
    ]


def oversized_pages(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a learning over the 8KB limit, since a learning holds one fact.

    A log has no limit: a long one is searched by its heading-aligned chunks.
    """
    return [
        Finding(
            "size",
            str(path),
            f"{path.stat().st_size} bytes; a learning holds one fact, split it, "
            f"the limit is {field.PAGE_LIMIT}",
            project=directory.parent.name,
        )
        for directory in paths.iter_field_dirs(vault)
        if directory.name == paths.LEARNINGS_DIR
        for path in field.iter_pages(directory)
        if path.stat().st_size > field.PAGE_LIMIT
    ]


def _blank(value: object) -> bool:
    """Report whether a frontmatter value is missing or an empty/whitespace string."""
    return not (isinstance(value, str) and value.strip())


def malformed_frontmatter(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a page whose frontmatter cannot be parsed, or a learning missing title or summary.

    A logs page with no frontmatter block is fine; a learnings page needs a title and a
    summary to be worth anything a search result shows, so it has nothing to be missing
    when it has no block at all.
    """
    findings = []
    for directory in paths.iter_field_dirs(vault):
        slug = directory.parent.name
        for path in field.iter_pages(directory):
            raw = path.read_bytes()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                findings.append(Finding("frontmatter", str(path), "not valid UTF-8", project=slug))
                continue
            try:
                meta, _body = parse(text)
            except MissingFrontmatterError:
                if path.parent.name == paths.LEARNINGS_DIR:
                    findings.append(
                        Finding("frontmatter", str(path), "missing title or summary", project=slug)
                    )
                continue
            except FrontmatterError as error:
                findings.append(Finding("frontmatter", str(path), str(error), project=slug))
                continue
            if path.parent.name == paths.LEARNINGS_DIR and (
                _blank(meta.get("title")) or _blank(meta.get("summary"))
            ):
                findings.append(
                    Finding("frontmatter", str(path), "missing title or summary", project=slug)
                )
    return findings


def unquoted_datetimes(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a page whose frontmatter carries a bare date or datetime.

    The spec requires quoting them: a YAML 1.1 parser types a bare value and a YAML 1.2
    parser leaves it a string, so what the page says would depend on which reads it. A
    block that cannot be parsed at all is left to the frontmatter check.
    """
    findings = []
    for directory in paths.iter_field_dirs(vault):
        slug = directory.parent.name
        for path in field.iter_pages(directory):
            try:
                keys = unquoted_datetime_keys(path.read_text(encoding="utf-8"))
            except (UnicodeDecodeError, FrontmatterError):
                continue
            if keys:
                message = f"{', '.join(keys)}: unquoted; quote the value"
                findings.append(Finding("datetime", str(path), message, project=slug))
    return findings


def _dead_root_message(root: str) -> str:
    if not Path(root).is_absolute():
        return f"root {root} is not an absolute path"
    return f"root {root} does not exist"


def dead_projects(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report this machine's project roots that no longer exist or name no project.

    A root is machine-local, so a project with no root on this machine is not a finding:
    its checkout is on another machine.
    """
    try:
        projects = registry.load(vault)
        recorded = roots.load(vault)
    except (registry.RegistryError, roots.RootsError) as error:
        # The message names only the file, so a roots file outside the vault gets its path.
        where = f"{error.path}: " if error.path else ""
        return [Finding(check="registry", path="", message=f"{where}{error}")]
    dead = [
        Finding(
            check="project",
            path=slug,
            message=_dead_root_message(project.root),
            project=slug,
        )
        for slug, project in sorted(projects.items())
        if project.root and not project.root_exists
    ]
    stray = [
        Finding(
            check="project",
            path=slug,
            message=f"this machine records root {root} for a project the registry does not hold",
            project=slug,
        )
        for slug, root in sorted(recorded.items())
        if slug not in projects
    ]
    return dead + stray


def unlisted_remotes(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report checkouts on this machine whose git remotes their registry entry lacks.

    Running a project command in such a checkout adds a remote no other project lists, so
    this covers the checkouts no command has visited since the remote was added. A remote
    another project lists is never added, and the person decides which project keeps it.
    """
    try:
        projects = registry.load(vault)
    except (registry.RegistryError, roots.RootsError):
        # dead_projects reports an unreadable registry.
        return []
    findings: list[Finding] = []
    for slug, project in sorted(projects.items()):
        if not project.root_exists:
            continue
        context = gitinfo.git_context(Path(project.root))
        # A root registered outside git can sit inside another repository, whose remotes
        # resolve never adds to this project, so reporting them would never clear.
        if context.repo_root != Path(project.root).resolve():
            continue
        unlisted = registry.unlisted_remotes(projects=projects, slug=slug, remotes=context.remotes)
        messages = (
            [
                (
                    f"checkout {project.root} has remotes the registry lacks: "
                    f"{', '.join(unlisted.addable)}; run: sessionmemory project --cwd "
                    f"{shlex.quote(project.root)}"
                )
            ]
            if unlisted.addable
            else []
        )
        if unlisted.unconfirmed:
            messages.append(
                f"checkout {project.root} shares no remote with project {slug!r}, which lists "
                f"{', '.join(project.remotes)}, so its remotes "
                f"{', '.join(unlisted.unconfirmed)} are not added; if the repository moved, "
                "add them to the project's remotes in _system/registry.toml; if it is a "
                f"different repository, delete the {slug} line from this machine's roots.toml "
                "and register it"
            )
        messages.extend(
            f"checkout {project.root} has remote {owned.remote}, which project "
            f"{owned.owner!r} lists, so commands in this checkout can resolve to "
            f"{owned.owner!r}; remove the remote from the project that should not have it, "
            "in the checkout or in _system/registry.toml"
            for owned in unlisted.owned_elsewhere
        )
        findings.extend(
            Finding(check="project", path=slug, message=message, project=slug)
            for message in messages
        )
    return findings


def ticked_backlog_lines(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a ticked top-level bullet in a backlog.

    A ticked line is finished work that should have been deleted. Every other top-level
    bullet counts as open, and an indented bullet is a note under an item.
    """
    findings = []
    for slug in paths.iter_project_slugs(vault):
        path = paths.backlog_path(vault, slug)
        if not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if backlog.is_ticked(line):
                message = f"line {number}: ticked; finished work is deleted, not ticked"
                findings.append(Finding("backlog", str(path), message, project=slug))
    return findings


_REFERENCE_SOURCES = (
    paths.SPECS_DIR,
    paths.RUNBOOKS_DIR,
    paths.REFERENCE_DIR,
    paths.LEARNINGS_DIR,
)
_REFERENCE_TARGETS = (*_REFERENCE_SOURCES, paths.LOGS_DIR)


def _reference_pattern(vault: Path) -> re.Pattern[str]:
    """Build the pattern for a mention of a vault page, anchored to a word boundary.

    The lookbehind admits a mention only at a line start or after whitespace or an opening
    quote or bracket, so `docs/specs/x.md` and a placeholder like `specs/<slug>.md` are
    not mentions. `plans/` is not a target: a plan is scratch and may be gone by design.
    """
    folders = "|".join(_REFERENCE_TARGETS)
    return re.compile(
        rf"(?<![^\s`'\"(\[<])(?:{re.escape(str(vault))}/)?"
        rf"(?:projects/(?P<slug>[A-Za-z0-9._-]+)/)?"
        rf"(?P<folder>{folders})/(?P<name>[A-Za-z0-9._-]+\.md)(?![A-Za-z0-9_])"
    )


def dangling_references(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a mention of a vault page that does not exist.

    Specs, runbooks, reference docs, and learnings are scanned line by line, fenced code
    included. A mention naming a project resolves there; any other resolves in the
    project that holds the mentioning file.
    """
    pattern = _reference_pattern(vault)
    findings = []
    for slug in paths.iter_project_slugs(vault):
        for folder in _REFERENCE_SOURCES:
            directory = paths.project_dir(vault, slug) / folder
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.md")):
                if not path.is_file() or field.is_debris(path.name):
                    continue
                text = path.read_text(encoding="utf-8", errors="replace")
                for number, line in enumerate(text.splitlines(), start=1):
                    for match in pattern.finditer(line):
                        owner = match["slug"] or slug
                        target = paths.project_dir(vault, owner) / match["folder"] / match["name"]
                        if not target.is_file():
                            mention = match[0].removeprefix(f"{vault}/")
                            message = f"line {number}: names {mention}, which does not exist"
                            findings.append(Finding("reference", str(path), message, project=slug))
    return findings


def spec_statuses(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report a spec whose status is unknown or unreadable, or superseded without a real successor.

    A spec with no status, or with no frontmatter block at all, is current and reports
    nothing. A block that cannot be parsed is reported here, since the frontmatter check
    reads only fields and a broken block silently makes the spec current.
    """
    findings = []
    for slug in paths.iter_project_slugs(vault):
        directory = paths.specs_dir(vault, slug)
        pages = field.iter_pages(directory) if directory.is_dir() else []
        siblings = {path.name for path in pages}
        for path in pages:
            try:
                meta, _body = parse(path.read_text(encoding="utf-8", errors="replace"))
            except MissingFrontmatterError:
                continue
            except FrontmatterError:
                message = "frontmatter cannot be parsed; status ignored"
                findings.append(Finding("spec", str(path), message, project=slug))
                continue
            findings.extend(
                Finding("spec", str(path), problem, project=slug)
                for problem in specs.status_problems(meta, filename=path.name, siblings=siblings)
            )
    return findings


def _diverged_message(item: localmd.Entry, *, ignored: bool, declined: bool) -> str | None:
    """Name what is wrong with a real file or folder where the link belongs.

    An identical copy the person declined is theirs to keep, so it is not sent to adopt.
    """
    try:
        match = localmd.contents_match(item)
    except OSError:
        return None
    if match is False:
        return f"{item.name} differs from the vault copy; {localmd.REPLACE_VAULT_COPY}"
    if match is None or ignored or declined:
        return None
    return (
        f"{item.name} is not ignored by git; run local adopt {shlex.quote(item.name)} "
        "to replace it with an ignored link"
    )


def _state_message(item: localmd.Entry, *, ignored: bool, declined: bool) -> str | None:
    """Name what is wrong with an untracked entry at the link path, given its state."""
    name = item.name
    current = localmd.state(item)
    if current is localmd.State.DANGLING:
        return f"{name} is a dangling symlink; run local sync to replace it"
    if current is localmd.State.DIVERGED:
        return _diverged_message(item, ignored=ignored, declined=declined)
    if ignored:
        return None
    if current is localmd.State.FOREIGN_LINK:
        return (
            f"{name} is not ignored by git, and a symlink to {item.link.resolve()} rather "
            "than the vault copy; remove it, then run local sync"
        )
    return f"{name} is not ignored by git; run local sync to add it to info/exclude"


def _checkout_message(
    co: localmd.Checkout, item: localmd.Entry, *, tracked: bool | None, declined: bool
) -> str | None:
    """Name what is wrong at one entry's link path, with advice that fits its state.

    A tracked entry and a diverged one each get one finding and no ignore advice, since
    `local sync` refuses to link both and the first remedy is a different command. An entry
    behind a symlinked or non-folder `.claude` path is reported once, since git cannot
    be asked about it. An unreadable entry is not judged, and `tracked` is None when git
    could not be asked, which leaves only the checks that need no git.
    """
    if localmd.blocked(co, item):
        if item.kind == "path":
            folder = localmd.blocking_folder(co, item)
            return f"{item.name} cannot be linked; {folder} is a symlink or not a folder"
        folder = item.name.partition("/")[0]
        return (
            f"{item.name} cannot be linked; .claude or .claude/{folder} is a symlink "
            "or not a folder"
        )
    if tracked is None or not (item.link.is_symlink() or item.link.exists()):
        return None
    if tracked:
        return (
            f"{item.name} is tracked by git; run git rm --cached {item.relpath} before adopting it"
        )
    try:
        return _state_message(item, ignored=localmd.ignored(co, item), declined=declined)
    except (localmd.LocalMdError, OSError):
        return None


def _repository_findings(item: localmd.Entry) -> list[Finding]:
    """Report a `.git` folder inside a vault skill or rule, which git commits as a gitlink."""
    if not item.target.is_dir() or item.target.is_symlink():
        return []
    try:
        inner = localtree.first_folder_named(item.target, frozenset({".git"}))
    except OSError:
        return []
    if inner is None:
        return []
    return [
        Finding(
            "local",
            str(inner),
            f"{item.name} holds a git repository, which the vault commits as an embedded "
            "repository rather than its files; move it out of the vault",
        )
    ]


def _import_findings(item: localmd.Entry) -> list[Finding]:
    """Report each relative `@` import in an entry that cannot resolve from the vault."""
    findings = []
    for source in localmd.import_sources(item, item.target):
        try:
            text = source.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        findings.extend(
            Finding(
                "local", str(source), f"@{target} resolves from the vault folder and will not load"
            )
            for target in localmd.relative_imports(text)
        )
    return findings


def _legacy_finding(vault: Path, slug: str) -> Finding | None:
    """Report a CLAUDE.local.md left at the project folder's top, with the remedy that fits."""
    legacy = paths.legacy_local_md_path(vault, slug)
    if not legacy.is_file():
        return None
    new = paths.local_dir(vault, slug) / paths.LOCAL_MD_FILE
    try:
        differs = new.exists() and new.read_bytes() != legacy.read_bytes()
    except OSError:
        differs = False
    if differs:
        message = (
            f"CLAUDE.local.md is at its old path and differs from {new}; keep one of them, "
            "delete the other, then run local sync"
        )
    else:
        message = (
            f"CLAUDE.local.md is at its old path; run local sync to move it into {paths.LOCAL_DIR}/"
        )
    return Finding("local", str(legacy), message)


_SETTINGS_MESSAGES: dict[localmd.CopyState, str] = {
    localmd.CopyState.DIFFERS: (
        "differs from the vault copy; run local sync to choose which copy to keep"
    ),
    localmd.CopyState.CHECKOUT_ONLY: "is only in the checkout; run local sync to keep a copy",
    localmd.CopyState.VAULT_ONLY: "is only in the vault; run local sync to keep a copy",
    localmd.CopyState.LINKED: (
        "is a symlink, which Claude Code cannot write through; replace it with a regular file"
    ),
}


def _settings_finding(co: localmd.Checkout, *, tracked: set[str] | None) -> Finding | None:
    """Report the settings copy when it waits on the person or cannot be copied.

    Nothing is reported when git could not say whether it tracks the file, since a
    tracked file would otherwise read as a difference.
    """
    if tracked is None:
        return None
    item = localmd.settings_entry(co)
    try:
        current = localmd.copy_state(co, item, tracked=item.name in tracked)
    except OSError:
        return None
    if current is localmd.CopyState.BLOCKED:
        message = (
            "cannot be synced; .claude is a symlink or not a folder"
            if localmd.blocked(co, item)
            else "cannot be synced; a copy is a folder or a symlink, not a regular file"
        )
    elif current is localmd.CopyState.TRACKED:
        message = f"is tracked by git; run git rm --cached {item.relpath} to keep it private"
    elif current is None or current not in _SETTINGS_MESSAGES:
        return None
    else:
        message = _SETTINGS_MESSAGES[current]
    return Finding("local", str(item.link), f"{item.name} {message}")


# Names under `local/` that entries found by location own, so they never need a manifest line.
_LOCATED = frozenset(
    {
        paths.LOCAL_MD_FILE,
        localmanifest.MANIFEST_NAME,
        localdeclined.DECLINED_NAME,
        "claude/skills",
        "claude/rules",
        f"claude/{localmd.SETTINGS_NAME}",
    }
)


def _unclaimed(local: Path, listed: set[str]) -> list[Path]:
    """List the topmost vault copies under `local/` that no entry names.

    A folder above a listed path is walked into rather than reported, since only part of
    it is claimed.
    """
    found: list[Path] = []

    def walk(folder: Path, prefix: str) -> None:
        for child in sorted(folder.iterdir()):
            rel = f"{prefix}{child.name}"
            if child.name.startswith(".") or rel in _LOCATED or rel in listed:
                continue
            above = rel == "claude" or any(other.startswith(f"{rel}/") for other in listed)
            if above and child.is_dir() and not child.is_symlink():
                walk(child, f"{rel}/")
            else:
                found.append(child)

    if local.is_dir():
        walk(local, "")
    return found


def _manifest_findings(co: localmd.Checkout) -> list[Finding]:
    """Report a manifest that cannot be used, lines with no vault copy, and unlisted copies."""
    manifest = localmd.manifest(co)
    findings = [
        Finding("local", str(co.local / localmanifest.MANIFEST_NAME), problem)
        for problem in manifest.problems
    ]
    for relpath in manifest.paths:
        item = localmd.path_entry(co, relpath)
        if not (item.target.is_symlink() or item.target.exists()):
            findings.append(
                Finding(
                    "local",
                    str(item.target),
                    f"{relpath} is listed in entries.toml but the vault holds no copy; "
                    "remove the line from entries.toml",
                )
            )
    # A line that cannot be used would make its own copy look unclaimed.
    if manifest.problems:
        return findings
    listed = {localmanifest.vault_relpath(relpath) for relpath in manifest.paths}
    try:
        unclaimed = _unclaimed(co.local, listed)
    except OSError as err:
        return [*findings, Finding("local", str(co.local), f"cannot be read: {err}")]
    findings.extend(
        Finding(
            "local",
            str(path),
            f"{path.relative_to(co.local).as_posix()} in the vault is not an entry; adopt it "
            "again from a checkout, or add its path to entries.toml",
        )
        for path in unclaimed
    )
    return findings


def _declined_findings(co: localmd.Checkout, *, checked: bool) -> list[Finding]:
    """Report a declined list that cannot be used and, when `checked`, names the checkout lacks.

    A missing name is only a suggestion, since another checkout of the project may hold it.
    """
    declined = localmd.declined(co)
    path = str(co.local / localdeclined.DECLINED_NAME)
    findings = [Finding("local", path, problem) for problem in declined.problems]
    if not checked:
        return findings
    for name in declined.names:
        link = localmd.entry(co, name).link
        if not (link.is_symlink() or link.exists()):
            findings.append(
                Finding(
                    "local",
                    path,
                    f"{name} is declined in {localdeclined.DECLINED_NAME} but this checkout has "
                    "no copy; remove the line if no other checkout has it",
                )
            )
    return findings


def _project_local_findings(
    vault: Path, slug: str, root: Path | None, projects: Mapping[str, registry.Project]
) -> list[Finding]:
    """Report one project's local entries, checking the checkout only when `root` exists."""
    findings = []
    legacy = _legacy_finding(vault, slug)
    if legacy is not None:
        findings.append(legacy)
    if root is not None and root.is_dir():
        checked = True
        co = localmd.checkout_at(vault=vault, slug=slug, root=root, projects=projects)
    else:
        checked = False
        co = localmd.vault_stand_in(vault=vault, slug=slug)
    findings.extend(_manifest_findings(co))
    try:
        items = localmd.vault_entries(co)
        odd = localmd.misshapen(co)
    except OSError as err:
        return [*findings, Finding("local", str(co.local), f"cannot be read: {err}")]
    findings.extend(
        Finding(
            "local",
            str(item.target),
            f"{item.name} in the vault is not a {localmd.SHAPES[item.kind]}; "
            "fix or remove it in the vault",
        )
        for item in odd
    )
    for item in items:
        findings.extend(_import_findings(item))
        findings.extend(_repository_findings(item))
    findings.extend(_declined_findings(co, checked=checked))
    if not checked:
        return findings
    try:
        tracked: set[str] | None = localmd.tracked_names(co, [*items, localmd.settings_entry(co)])
    except localmd.LocalMdError:
        tracked = None
    refused = set(localmd.declined(co).names)
    settings = _settings_finding(co, tracked=tracked)
    if settings is not None:
        findings.append(settings)
    for item in items:
        message = _checkout_message(
            co,
            item,
            tracked=None if tracked is None else item.name in tracked,
            declined=item.name in refused,
        )
        if message is not None:
            findings.append(Finding("local", str(item.link), message))
    return findings


def local_instructions(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report problems with a project's local entries kept in the vault.

    Covers a vault copy of CLAUDE.local.md left at its old path, a relative `@import`
    that cannot resolve from the vault folder, and at the registered root, per entry, a
    tracked path, a dangling link, a copy that has drifted from the vault, and a link or
    copy that git does not ignore, plus a settings copy waiting on the person or one that
    cannot be copied. Also covers `entries.toml`: a file it cannot use, a listed path with
    no vault copy, and a vault copy no entry names. And `declined.toml`: a file it cannot
    use, and at the registered root, a declined name the checkout has no copy of.
    """
    try:
        projects = registry.load(vault)
    except registry.RegistryError:
        # dead_projects reports an unreadable registry.
        projects = {}
    findings = []
    for slug in paths.iter_project_slugs(vault):
        project = projects.get(slug)
        root = Path(project.root) if project and project.root else None
        findings.extend(
            replace(finding, project=slug)
            for finding in _project_local_findings(vault, slug, root, projects)
        )
    return findings


# Larger files are data, not text a person wrote paths into.
_SCANNED_FILE_LIMIT = 1_000_000
LINKED_HOME_REMEDY = "write it under ~ or relative to the entry"
SETTINGS_HOME_REMEDY = "edit or remove the rule that holds it"


def _raise_walk_error(err: OSError) -> None:
    raise err


def _entry_files(root: Path) -> list[Path]:
    """List the regular files of an entry's vault copy, outside folders adopt keeps out.

    Raises:
        OSError: When a folder of the entry cannot be listed.
    """
    if root.is_symlink():
        return []
    if root.is_file():
        return [root]
    found: list[Path] = []
    for parent, dirs, files in root.walk(on_error=_raise_walk_error):
        dirs[:] = sorted(name for name in dirs if name not in localmd.KEPT_OUT_FOLDERS)
        found.extend(path for name in sorted(files) if not (path := parent / name).is_symlink())
    return found


def _foreign_home(path: Path) -> machinepaths.ForeignHome | None:
    """Find another machine's home folder in a text file, skipping large and binary files.

    Raises:
        OSError: When the file cannot be read.
    """
    with path.open("rb") as handle:
        data = handle.read(_SCANNED_FILE_LIMIT + 1)
    if len(data) > _SCANNED_FILE_LIMIT:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return machinepaths.first_foreign_home(text, home=Path.home())


def foreign_home_message(label: str, found: machinepaths.ForeignHome, remedy: str) -> str:
    """Word the finding for a file naming another machine's home, so tests can match it.

    Args:
        label (str): The entry's name, as a person reads it.
        found (machinepaths.ForeignHome): The home folder found and its line.
        remedy (str): What the person does about it.

    Returns:
        str: The finding's message.
    """
    return (
        f"{label} names {found.path} on line {found.line}, which is not this machine's "
        f"home folder; {remedy}"
    )


def _file_foreign_home(label: str, path: Path, remedy: str) -> Finding | None:
    """Report one file that names another machine's home, or that cannot be read."""
    try:
        found = _foreign_home(path)
    except OSError as err:
        return Finding("local", str(path), f"{label} cannot be read: {err}")
    if found is None:
        return None
    return Finding("local", str(path), foreign_home_message(label, found, remedy))


def _project_foreign_homes(
    vault: Path, slug: str, root: Path | None, projects: Mapping[str, registry.Project]
) -> list[Finding]:
    """Report one project's vault copies, and its checkout's settings, naming another home."""
    checked = root is not None and root.is_dir()
    co = (
        localmd.checkout_at(vault=vault, slug=slug, root=root, projects=projects)
        if checked and root is not None
        else localmd.vault_stand_in(vault=vault, slug=slug)
    )
    try:
        files = [
            (item, path) for item in localmd.vault_entries(co) for path in _entry_files(item.target)
        ]
    except OSError as err:
        return [Finding("local", str(co.local), f"cannot be read: {err}")]
    scanned = [(item.name, path, LINKED_HOME_REMEDY) for item, path in files]
    # The vault's copy holds placeholders, so a literal home in it was written by an
    # earlier version and would reach this checkout unchanged.
    vault_settings = localmd.entry(co=co, name=localmd.SETTINGS_NAME).target
    if vault_settings.is_file() and not vault_settings.is_symlink():
        scanned.append((localmd.SETTINGS_NAME, vault_settings, SETTINGS_HOME_REMEDY))
    unchecked: list[Finding] = []
    if checked:
        try:
            settings = localmd.settings_entry(co).link
        except (localmd.LocalMdError, OSError) as err:
            message = f"{localmd.SETTINGS_NAME} cannot be checked: {err}"
            unchecked.append(Finding("local", str(co.root), message))
        else:
            if settings.is_file() and not settings.is_symlink():
                scanned.append((localmd.SETTINGS_NAME, settings, SETTINGS_HOME_REMEDY))
    findings = [
        finding
        for label, path, remedy in scanned
        if (finding := _file_foreign_home(label, path, remedy)) is not None
    ]
    return [*findings, *unchecked]


def foreign_home_paths(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report local entries that name a home folder other than this machine's.

    A linked entry is one file every machine reads, so an absolute path under one
    machine's home folder breaks on the others, and only a person can rewrite it. Covers
    every file of each linked entry's vault copy, the vault's `settings.local.json`, and,
    where the checkout exists on this machine, its `settings.local.json`, for a path
    `local sync` cannot translate.
    """
    try:
        projects = registry.load(vault)
    except registry.RegistryError:
        # dead_projects reports an unreadable registry.
        projects = {}
    findings = []
    for slug in paths.iter_project_slugs(vault):
        project = projects.get(slug)
        root = Path(project.root) if project and project.root else None
        findings.extend(
            replace(finding, project=slug)
            for finding in _project_foreign_homes(vault, slug, root, projects)
        )
    return findings


def _log_shas(logs: Path) -> dict[Path, list[str]]:
    """Map each log that lists commits to its shas."""
    found: dict[Path, list[str]] = {}
    for log in field.iter_pages(logs):
        try:
            _meta, body = parse(log.read_text(encoding="utf-8", errors="replace"))
        except FrontmatterError:
            # malformed_frontmatter reports it.
            continue
        shas = [line.sha for line in changes.parse(body)]
        if shas:
            found[log] = shas
    return found


def orphaned_commits(vault: Path, _embedder: Embedder) -> list[Finding]:
    """Report logs that list commits no branch, remote-tracking ref, or tag contains.

    Local only: no fetch and no `gh`. A project whose root is missing or is not a
    repository's top-level directory, or where git cannot answer, is skipped. So is a
    shallow clone or one with a narrowed fetch refspec, since commits below the cut or on
    an unfetched branch may still exist and reconcile leaves them unchecked. An ambiguous
    short sha may be on trunk, so it is not counted.
    """
    try:
        projects = registry.load(vault)
    except registry.RegistryError:
        # dead_projects reports an unreadable registry.
        return []
    findings = []
    for slug in paths.iter_project_slugs(vault):
        project = projects.get(slug)
        root = Path(project.root) if project and project.root else None
        if root is None or not root.is_dir():
            continue
        listed = _log_shas(paths.logs_dir(vault, slug))
        if not listed:
            continue
        repo = commits.Repository(root)
        try:
            if not repo.is_repository() or repo.is_shallow():
                continue
            if repo.origin_url() is not None and not repo.fetches_all_branches():
                continue
            expansion = repo.expand({sha for shas in listed.values() for sha in shas})
            reachable = repo.ref_commits()
        except commits.CommitsError:
            continue
        for log, shas in listed.items():
            count = sum(
                1
                for sha in shas
                if sha not in expansion.ambiguous and expansion.full.get(sha) not in reachable
            )
            if count:
                plural = "s" if count != 1 else ""
                findings.append(
                    Finding(
                        "commits",
                        str(log),
                        f"lists {count} commit{plural} no branch contains; run: sessionmemory reconcile",
                        project=slug,
                    )
                )
    return findings


STALE_INDEX_MESSAGE = "index is behind its pages; run: sessionmemory reindex"


def _is_stale(directory: Path, embedder: Embedder) -> str | None:
    index = fieldindex.index_path(directory, embedder)
    if not index.is_file():
        return None
    try:
        conn = fieldindex.connect(index)
    except sqlite3.DatabaseError:
        return "index is not a readable database; run: sessionmemory reindex"
    try:
        if fieldindex.is_outdated(conn=conn, field_dir=directory):
            return STALE_INDEX_MESSAGE
        stored = {
            row["filename"]: row["sha256_hash"]
            for row in conn.execute("SELECT filename, sha256_hash FROM pages")
        }
    finally:
        conn.close()
    current = {
        path.name: hashlib.sha256(path.read_bytes()).digest()
        for path in field.iter_pages(directory)
    }
    return None if stored == current else STALE_INDEX_MESSAGE


def stale_indexes(vault: Path, embedder: Embedder) -> list[Finding]:
    """Report a field or specs directory whose index is unreadable or behind its pages."""
    findings = []
    for directory in paths.iter_index_dirs(vault):
        message = _is_stale(directory, embedder)
        if message:
            findings.append(
                Finding("index", str(directory), message, project=directory.parent.name)
            )
    return findings


CHECKS: tuple[Callable[[Path, Embedder], list[Finding]], ...] = (
    nonconformant_names,
    oversized_pages,
    malformed_frontmatter,
    unquoted_datetimes,
    dead_projects,
    unlisted_remotes,
    ticked_backlog_lines,
    dangling_references,
    spec_statuses,
    local_instructions,
    foreign_home_paths,
    orphaned_commits,
    stale_indexes,
)


def short_path(vault: Path, finding: Finding) -> str:
    """Return the finding's path as a report under its project heading shows it.

    A path in the project's vault folder is made relative to that folder. A checkout path
    stays whole, since a project can have several checkouts and a relative one would read
    as a vault path. The `project` check names a slug, not a path, so it shows none.

    Args:
        vault: The vault the finding came from.
        finding: One finding from `run`.

    Returns:
        The path to show, or empty when there is none.
    """
    if finding.check == "project":
        return ""
    if not (finding.project and finding.path):
        return finding.path
    path = Path(finding.path)
    folder = paths.project_dir(vault, finding.project)
    return path.relative_to(folder).as_posix() if path.is_relative_to(folder) else finding.path


def run(vault: Path, embedder: Embedder) -> list[Finding]:
    """Run every check and return what they found, one failing check never stopping the rest."""
    findings: list[Finding] = []
    for check in CHECKS:
        try:
            findings.extend(check(vault, embedder))
        # Doctor always exits 0, so a check that fails in any way is reported as a finding.
        except Exception as err:  # noqa: BLE001
            findings.append(
                Finding("doctor", str(vault), f"{getattr(check, '__name__', check)} failed: {err}")
            )
    return findings
