"""Assemble and render what a project's session starts with.

Guidance first, then titles. Titles rather than nothing because an agent does not
reliably decide to search; titles rather than summaries because this is a push channel
and must stay small. Bodies never enter an injection.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import date, timedelta
from typing import TYPE_CHECKING

from sessionmemory.lib import backlog, config, field, paths, registry

if TYPE_CHECKING:
    from pathlib import Path

_LEADING_PUNCTUATION = "`'\"([{<*_~"
REVIEW_MIN_LEARNINGS = 10
REVIEW_INTERVAL_DAYS = 30


@dataclass(frozen=True)
class Injection:
    """Everything one project's session start receives."""

    project: str
    titles: tuple[str, ...]
    open_backlog: int
    specs: int
    reference: tuple[str, ...]
    runbooks: tuple[str, ...] = ()
    reviewed: str = ""
    review_due: bool = False
    backlog_topics: dict[str, int] = dataclass_field(default_factory=dict)


def _sort_key(title: str) -> str:
    """Order by the first letter or digit, so a title opening with a code span sorts with its word."""
    return title.lstrip(_LEADING_PUNCTUATION).casefold()


def _titles(directory: Path) -> tuple[str, ...]:
    titles = [field.read_page(path).title or path.stem for path in field.iter_pages(directory)]
    return tuple(sorted(titles, key=_sort_key))


def _open_backlog(path: Path) -> int:
    if not path.is_file():
        return 0
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if backlog.is_item(line))


def _spec_count(directory: Path) -> int:
    return sum(1 for _ in field.iter_pages(directory))


def _listed_docs(directory: Path) -> tuple[str, ...]:
    """List every markdown file, conformant name or not, since a doc moved in by hand keeps its name."""
    if not directory.is_dir():
        return ()
    return tuple(
        sorted(
            path.name
            for path in directory.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".md"
            # A dotfile is hidden metadata, such as a macOS `._` resource fork, not a doc.
            and not path.name.startswith(".")
            and not field.is_debris(path.name)
        )
    )


def _reviewed(vault: Path, slug: str) -> str:
    """Read the project's last review day, or "" when the registry cannot be read.

    The guard is for library callers only. The CLI exits on an unreadable registry before
    this runs, since that is an error the user must fix.
    """
    try:
        project = registry.load(vault).get(slug)
    except (registry.RegistryError, OSError, UnicodeDecodeError):
        return ""
    return project.reviewed if project else ""


def _review_due(*, learnings: int, reviewed: str, today: str) -> bool:
    if learnings < REVIEW_MIN_LEARNINGS:
        return False
    try:
        elapsed = date.fromisoformat(today) - date.fromisoformat(reviewed)
    except ValueError:
        return True
    return elapsed > timedelta(days=REVIEW_INTERVAL_DAYS)


def build(
    vault: Path, slug: str, *, today: str | None = None, reviewed: str | None = None
) -> Injection:
    """Read the project's pages and files; the index is never consulted here.

    Specs are counted rather than listed. A spec outlives the work it describes, so a
    list of them is a changelog rather than open work, and it grows without bound. The
    count says whether listing `specs/` is worth a call, which is all a session needs.

    Reference docs and runbooks are listed by filename. They are few and edited in place
    rather than accumulated, and a name a session recognizes is what sends it to read one.

    `reviewed` is the project's last review day when the caller already loaded its
    registry entry, or None to read it here.
    """
    titles = _titles(paths.learnings_dir(vault, slug))
    if reviewed is None:
        reviewed = _reviewed(vault, slug)
    return Injection(
        project=slug,
        titles=titles,
        open_backlog=_open_backlog(paths.backlog_path(vault, slug)),
        backlog_topics=backlog.topic_counts(paths.backlog_path(vault, slug)),
        specs=_spec_count(paths.specs_dir(vault, slug)),
        reference=_listed_docs(paths.reference_dir(vault, slug)),
        runbooks=_listed_docs(paths.runbooks_dir(vault, slug)),
        reviewed=reviewed,
        review_due=_review_due(
            learnings=len(titles), reviewed=reviewed, today=today or config.today()
        ),
    )


GUIDANCE = """## Using this vault

Durable memory for this project lives in a vault of markdown pages. Nothing below is
loaded for you: the titles show what the vault holds, each one `{command} search` away.
The project's folder holds `learnings/` and `logs/`, searched by meaning and by exact
words, beside `specs/`, `runbooks/`, `reference/`, and `backlog.md`, ordinary files
you Read and Edit. `{command} path <kind>` prints one path, where kind is project, learnings,
logs, specs, runbooks, reference, or backlog; `{command} path --json` prints them all for a
script. Edit those files with the Edit tool, or with the literal
path `{command} path <kind>` printed. A command such as
`B="$({command} path backlog)"; sed -i ... "$B"` is blocked on a protected branch,
because a safety hook cannot resolve a path that a command substitution sets.

  - Before assuming nothing was written down, search: `{command} search "<words>"`
    prints each hit's path, title, and summary; `--read` adds every hit's whole page.
    Query with a few distinctive words (names, identifiers, flags, file names, error
    text), not a sentence: an exact identifier also finds a page holding it when few
    pages do. No hits means nothing is recorded; do not loosen the query.
  - Past sessions: `{command} search "<words>" --logs`, for why something was decided, a
    fix already tried, a change made outside the repository, or what an outside party
    did. For what code changed and when, use `git log`.
  - Open work: `backlog.md`. Every top-level bullet is an open item, and the indented
    lines under it are its detail. The count below lists items by topic; read only the
    lines you need, such as `grep -n '#<topic>]' <backlog path>`, not the whole file.
    Items sit under a `## <kind>` heading (feat, fix, refactor, perf, docs, test, build,
    ci, decide), sized S, M, or L, in the shape
    `- [S] <imperative description> - <YYYY-MM-DD> [#topic]`. Add one with
    `{command} new backlog --kind <kind> --size <S|M|L> --title "..." --topic <topic> --cwd .`,
    which writes that shape and creates the file or heading when missing. Keep the title
    to one short sentence. Pass context (why, where, what was tried) with `--detail "..."`,
    or with `--detail-file -` and a `<<'EOF'` heredoc when it holds a backtick, `$`, or
    quote. Write the item for the user reading it weeks later, who knows the product but
    not the code and never saw this session: name the change in the product's words, not
    this session's terms or the code's names, and put files, approach, and any non-obvious
    reason in the detail.
    Questions for the user go under `## decide`. Two things are not backlog items: a
    manual check you cannot run, which you hand to the user in your reply, and a note to
    add to a spec, CLAUDE.md, a rules file, or other agent instructions. Edit a spec in
    the session that settles the point; a fact worth keeping is captured as a learning
    at session end. Delete a finished item with its
    detail, and one that will never be done; never tick or annotate it. Git history
    records what was finished.
  - Specs: `specs/` holds one design record per feature, named `<date>-<topic>.md` and
    kept after the work ships. Before designing or changing a feature, search them so a
    settled decision is not reopened: `{command} search "<words>" --specs` matches each
    spec's whole text, and `--include-retired` adds superseded and abandoned specs.
    `{command} new spec --title "..." --cwd .` creates one and prints its path. Open every
    spec with a short paragraph directly under the `# ` title saying what it is for. A
    search shows the frontmatter `summary`, else a goal or purpose section's first
    paragraph, else that opening one. Every spec carries a `status`: `draft`, `shipped`,
    `superseded`, or `abandoned`. Set `status: shipped` when its work ships; a spec with
    no frontmatter block gets one holding only `status`. Replace a spec with
    `{command} new spec --title "..." --supersedes <old filename> --cwd .`, which marks
    the old one superseded.
  - Runbooks: `runbooks/` holds step-by-step procedures to follow by hand, such as
    configuring a service, rotating a credential, or recovering from an outage. Create
    every one with `{command} new runbook --title "..." --cwd .`, which prints its path;
    never write one in another folder or the repository.
  - Reference: `reference/` holds this project's private docs, kept out of its
    repository, such as hosting settings, where each credential lives, or a data
    dictionary. Any it holds are listed below; before working in an area, read the one
    whose name matches. Edit a doc in place to keep it current. Create one with
    `{command} new reference --title "..." --cwd .`, which prints its path. Public
    documentation stays in the repository.
  - The hooks commit the vault. Never commit it, and never tell the user vault changes
    are left uncommitted.
  - Learnings are captured at session end, not by you mid-session. When the user asks
    you to remember something about this project, or to keep a learning now, run
    `{command} new learning --title "..." --summary "..." --cwd .`, never your own memory
    files; it creates the page and prints the path to write prose into. Title and
    summary state the fact, not the topic. Keep a learning under 8KB; put more detail in
    another learning."""


def render(injection: Injection, *, command: str = "sessionmemory") -> str:
    """Render the block a session start receives: guidance, then titles, then work."""
    lines = [GUIDANCE.format(command=command), "", "## What this project knows", ""]
    lines.extend(f"  - {title}" for title in injection.titles)
    if not injection.titles:
        lines.append("  nothing yet")
    if injection.review_due:
        reviewed = injection.reviewed or "never"
        nudge = (
            f"  Learnings last reviewed: {reviewed}. At a natural stopping point, "
            "suggest /sessionmemory:review to the user."
        )
        lines.extend(["", nudge])
    if injection.reference:
        lines.extend(["", "## Reference docs", ""])
        lines.extend(f"  reference/{name}" for name in injection.reference)
    if injection.runbooks:
        lines.extend(["", "## Runbooks", ""])
        lines.extend(f"  runbooks/{name}" for name in injection.runbooks)
    lines.extend(["", "## Open work", ""])
    item = "item" if injection.open_backlog == 1 else "items"
    open_line = f"  {injection.open_backlog} open backlog {item}"
    if injection.backlog_topics:
        by_topic = ", ".join(f"#{tag} {count}" for tag, count in injection.backlog_topics.items())
        open_line += f", by topic: {by_topic}"
    lines.append(open_line)
    spec = "spec" if injection.specs == 1 else "specs"
    lines.append(f"  {injection.specs} {spec} in specs/")
    return "\n".join(lines)


def payload(injection: Injection, *, command: str) -> dict[str, object]:
    """Build the machine-readable form, a superset of the prose."""
    return {
        "guidance": GUIDANCE.format(command=command),
        "project": injection.project,
        "titles": list(injection.titles),
        "open_backlog": injection.open_backlog,
        "backlog_topics": dict(injection.backlog_topics),
        "specs": injection.specs,
        "reference": list(injection.reference),
        "runbooks": list(injection.runbooks),
        "reviewed": injection.reviewed,
        "review_due": injection.review_due,
    }
