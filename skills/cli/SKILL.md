---
name: cli
description: Use when writing a spec, a plan, a runbook, a reference doc, or a learning that should outlive this session, or when looking for knowledge an earlier session in this repository recorded. Covers the project-memory vault CLI - searching this project's pages by meaning and by exact words, creating a page, and finding where this project's files live.
---

# Vault CLI

This repository's durable memory lives in its own folder of a vault. The folder
holds:

- `learnings/`, a flat field of markdown pages, searched by meaning and by exact words.
- `logs/`, a field of past sessions git does not record, searched the same way.
- `specs/`, design records, indexed for `search --specs`, not a field.
- `plans/`, `runbooks/`, and `reference/`, ordinary files.
- `backlog.md`, the list of open work.

The CLI does only what Read, Grep, and Write cannot: it searches pages by meaning
and by exact words, it creates pages, and it writes a backlog item in its full shape.

## Resolve the CLI once

```bash
CLI="$("${CLAUDE_SKILL_DIR}/../../hooks/vault-path.py" --cli)"
```

Use `$CLI` for every command below. If the command exits non-zero, there is no
vault on this machine. Say so and continue with your task. Nothing here is
required.

## Search before you assume

```bash
"$CLI" search "connection pooling"               # this project's learnings
"$CLI" search "connection pooling" --read        # every hit's whole page, in one call
"$CLI" search "deploy failed migration" --logs   # past sessions
"$CLI" search "retry policy" --specs             # design records in specs/
"$CLI" search "retry policy" --specs --include-retired   # also superseded and abandoned specs
"$CLI" search "ruff" --json                      # path, title, summary, distance, matched_by per hit
```

Search with a few distinctive words: names, identifiers, error text. Keywords separate
the page that answers from its neighbors more clearly than a full sentence does, and
a paraphrase of those words still matches. A query naming an exact identifier, flag,
file name, or error text also finds a page holding it when few pages do.

Search the logs for why something was decided, a fix already tried, a change made
outside the repository, or what an outside party did. For what code changed and when,
use `git log`. Learnings hold the distilled facts.

Search specs before designing or changing a feature. A search matches a spec's whole
text, and the hit shows the spec's summary. A search hides superseded and
abandoned specs unless you pass `--include-retired`.

Each hit is a path. Read it, or pass `--read` to get every hit's page in one call.
`search` refreshes the index before it queries, so a page written a moment ago is
already found. A hit has to stand out from the rest of its field. If nothing does,
`search` returns no results rather than the nearest pages. No results means nothing
is recorded, not that the query needs loosening.

## Find this project's files

The path command prints one absolute path:

```bash
"$CLI" path <kind> --cwd .
```

`kind` is project, learnings, logs, specs, plans, runbooks, reference, or backlog.
`"$CLI" path --cwd .` prints all of them, one per line, and `--json` prints them as a
mapping for a script.

`backlog.md`, specs, plans, runbooks, and reference docs are ordinary files. Read and Edit them directly.
The CLI only adds to them.

## Create a learning

The CLI creates every learning. It owns the filename, the uuid, and the dates.
Never create a learning with the Write tool.

```bash
"$CLI" new learning --title "..." --summary "..." --cwd . --body-file - <<'EOF'
The whole page, however long, with no shell quoting to get wrong.
EOF
```

Every future session sees the title at start, and a search returns the summary.
Both must state the fact, not the topic. Keep a learning under 8KB. More detail
is a second learning.

Do not create a learning mid-session unless the user asks for one. A learning is a
judgment about what mattered, and that judgment is only sound in hindsight. The
end-of-session sweep makes it. When the user asks you to remember something about
this project, or to keep a learning now, record it with `new learning`. Never use
your own memory files for it.

## Create a spec, a plan, or a runbook

A spec, a plan, and a runbook are files with a title and dates. A spec's or plan's
filename leads with its creation date; a runbook's is the title's slug alone:

```bash
"$CLI" new spec --title "..." --cwd . --body-file - <<'EOF'
...
EOF
"$CLI" new plan --title "..." --cwd .
"$CLI" new runbook --title "..." --cwd .
```

Open every spec with a short paragraph directly under its `# ` title saying what it
is for. A search shows the frontmatter `summary:`, else the first paragraph of a goal
or purpose section, else that opening paragraph, so for a spec with neither, the
opening paragraph is what results show and what the search embeds.

A spec carries a `status`: `draft` (the default for a new spec), `shipped`,
`superseded`, or `abandoned`. Set `status: shipped` in its frontmatter when its work
ships. To replace a spec, create the new one with the old one named, which marks the
old one `superseded` and records `superseded_by`:

```bash
"$CLI" new spec --title "..." --supersedes <old filename> --cwd .
```

A runbook is a step-by-step procedure to follow by hand, such as configuring a
service or rotating a credential. Every runbook goes in `runbooks/` through
`new runbook`, never in another folder or the repository. A runbook is kept current
by editing it in place, so `new runbook` refuses a title whose file already exists.
Edit that file instead.

## Create a reference doc

A reference doc is a private document about the project that stays out of its
repository, such as hosting settings, where each credential lives, or a data
dictionary. Public documentation stays in the repository.

```bash
"$CLI" new reference --title "..." --cwd .
```

The filename is the title's slug with no date. A reference doc is kept current by
editing it in place, so `new reference` refuses a title whose file already exists.
Edit that file instead.

## Add a backlog item

A backlog item is one top-level bullet, under any heading or none, and the session
start counts every such bullet as open. The full shape carries a size of S, M, or
L, today's date, and a topic tag, and the size, date, and topic are optional. The
CLI writes the full shape under a `## <kind>` heading, and it creates the file or
the heading when either is missing:

```bash
"$CLI" new backlog --kind feat --size S --title "cache the model between reindex runs" --topic index \
  --detail "reindex loads the model once per field; lib/embed.py builds it fresh each call" --cwd .
```

`--kind` is one of feat, fix, refactor, perf, docs, test, build, ci, or decide.
Put a question for the user to answer under `--kind decide`. Keep the title to one
short sentence. Write the item for the user reading it weeks later, who knows the
product but not the code and never saw this session: say what changes in the
product's words, not this session's terms or the code's names, and put files and
approach in the detail, with the reason when it is not obvious. Put the context a later session needs (why, where, what was tried)
in `--detail`, which the CLI writes as nested bullets under the item, one per line
of the text. When the detail holds a backtick, `$`, or a quote, pass it with
`--detail-file -` and a `<<'EOF'` heredoc instead, or the shell runs or expands it. Indented lines are never counted as items. The command warns when a topic is new, a title is too
long for one line, or the detail is long enough to belong in a spec.

Two things are not backlog items. A manual check you cannot run is a step for the
user: name it in your reply. A note to add to a spec, CLAUDE.md, a rules file, or
other agent instructions is not deferred work: edit a spec in the session that
settles the point, and a fact worth keeping is captured as a learning at session end.

Delete a finished item from `backlog.md` directly, together with its indented
detail lines. Delete an item that will never be done the same way. The line has no
checkbox to tick. Git history is the record of what was finished.

## The vault is committed for you

The hooks commit the vault. Do not commit it, and do not tell the user vault
changes are left uncommitted.

## Delete a page

Delete a page that is wrong or spent. There is no status to move it to. The
vault's git history is the undo.

```bash
"$CLI" delete <path> [<path>...]
```

## Register a project

A project must be registered before it can hold pages. Registration decides
nothing else:

```bash
"$CLI" project register --cwd .
"$CLI" path --cwd . --json        # every path, once registered
```

If it refuses because the folder is excluded, the person chose to keep it out of the
vault. Tell them which entry matched and stop. Never edit the exclude list to get past it.
If it refuses because an entry in the exclude list cannot be used, show them the line and
ask what the entry was meant to be.
