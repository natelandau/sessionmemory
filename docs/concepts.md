# Concepts

A vault is a directory of markdown, one folder per project, plus a vector index that the
markdown alone can rebuild. This page describes what is in it.

## The vault is markdown

Every durable thing this tool keeps is a markdown file you can read, edit, move, and
delete with any editor. The CLI creates pages and searches them by meaning and by exact
words. It does no other work on your files, because an agent already reads, greps, and
writes markdown well, and it cannot embed text.

Make the vault a git repository. Git is what recovers a page you deleted, and the plugin
commits the vault when a session starts and again when a session ends. If you use the
vault on more than one machine, give it a remote and turn on `vault.sync`. The plugin then
pulls and pushes the vault each session, as
[the plugin guide](plugin.md#syncing-the-vault-between-machines) describes.

## Vault layout

```
<vault>/
  _system/vault.toml                 the marker that identifies a vault
  _system/registry.toml              git remotes -> project name
  projects/<name>/
    learnings/                       a field
      <slug>.md                      pages
      nomic-embed-text-v1.5.sqlite3  vector index (gitignored, derived)
    logs/                            a second field, past sessions git does not record
      <date>-<time>.md
      nomic-embed-text-v1.5.sqlite3
    specs/<date>-<slug>.md           plain files, indexed for search --specs, not a field
      nomic-embed-text-v1.5.sqlite3  vector index (gitignored, derived)
    plans/<date>-<slug>.md           scratch (gitignored)
    runbooks/<slug>.md
    reference/<slug>.md
    backlog.md                       a list of open work, not a page
    local/                           private files that checkouts link to or copy
      CLAUDE.local.md
      entries.toml                   the paths you adopted by name
      declined.toml                  the entries you declined to adopt
      claude/skills/<name>/
      claude/rules/<name>.md
```

`learnings/` and `logs/` are fields: flat directories of pages, each with its own
index file. `specs/` has an index file of the same kind, but it is not a field. A spec has
no summary field and no size limit, and the index embeds a derived text rather than the
file (see [The index](#the-index)). `plans/`, `runbooks/`, `reference/`, `backlog.md`, and
`local/` are never indexed, which is what keeps the backlog or a plan from being embedded
as memory.

A project's files are found by its slug and nothing else. There is no global folder, and
no page belongs to more than one project.

The vault syncs between machines, and a checkout can be at a different path on each
one. For this reason the vault does not keep checkout paths. Each machine keeps its own
in `~/.local/state/sessionmemory/roots.toml`, or under `$XDG_STATE_HOME` when that
variable is set. A git repository with a remote finds its project on any machine, and
the first command run in it records the checkout's path, unless the folder is
[excluded](plugin.md#excluding-folders). A folder with no remote joins
its project on another machine through `sessionmemory project register --slug`.

A project's remotes in the registry grow with its checkouts. If a checkout has a remote
that the registry does not list, such as a remote added after the project was registered,
the next command run in the checkout adds it. Other machines can then find the project
by that remote. The registry never removes a remote, because a checkout on another
machine can still use it. If the registry lists remotes for the project and the checkout
shares none of them, for example after the repository moved to another host, the command
adds nothing and `sessionmemory doctor` reports the checkout.

## A page

A page is markdown with five frontmatter fields. Three of them are mechanical, and the
CLI writes them. The other two, `title` and `summary`, are the judgments, and each one
carries real weight: the title is what a session sees at its start, and the summary is
what a search result shows.

```markdown
---
title: Tests suppress INP001 per-file; tests/__init__.py would break pytest imports
uuid: f9f4b530-4c7c-414f-a994-cde3ff352e87
summary: Test files suppress INP001 with per-file noqa comments rather than adding tests/__init__.py,
  which would change how pytest imports the suite.
created: '2026-08-14T21:09:50Z'
updated: '2026-08-14T21:09:50Z'
---
The `tests/` directory intentionally has no `__init__.py`. Adding one is ruff's
own suggested fix for INP001 ("file is part of an implicit namespace package"),
but it changes pytest's import mode in ways that can break test discovery and
import resolution for this suite.

Each test file instead carries a file-level `# ruff: noqa: INP001` comment.
New test files must include this comment to stay lint-clean.

## Read when

- adding a new test file under tests/
- seeing INP001 violations in test files
- considering whether to add tests/__init__.py
```

The body is prose, and every heading in it is prose too. The `## Read when` section above
is a convention the author of that page chose. Nothing in the CLI reads it. Cite the file,
the commit, or the URL a fact came from wherever one exists.

Keep a learning under 8192 bytes, because a learning holds one fact. More detail is a
second learning, never a longer one. `sessionmemory doctor` reports a learning over the
limit.

A log has no size limit, and search finds text anywhere in it. Search cuts a page longer
than 8192 bytes into parts at its headings. Each part is at most 8192 bytes and starts
with the page's title and summary. Search ranks the page by the part closest to the
query, and shows the page once.

A filename is ASCII lowercase letters, digits, and hyphens, and it starts and ends with a
letter or a digit. `sessionmemory new learning` derives the name from the title and takes
the first free one, so two pages written with the same title get two files. A page you add
by hand under any other name is reported by `sessionmemory doctor` and is never indexed.

## Specs, plans, runbooks, reference docs, and the backlog

These sit beside the fields. Only specs are embedded, and only for `search --specs`, which
matches the whole text of each spec. `sessionmemory new spec`, `sessionmemory new plan`,
`sessionmemory new runbook`, and `sessionmemory new reference` write `title`, `created`,
and `updated`, and a spec also gets `status: draft`. After that they are ordinary files,
so edit them directly.

A spec or plan records work at the time it was designed, so its file is named for its
local creation date and title, as `2026-09-03-export-invoices-as-ubl.md`. A plan is
scratch for the work it describes, so the vault's `.gitignore` and the plugin's commits
both keep `plans/` out of git. A spec is committed like any other file.

A spec carries a `status`, because it outlives the work it describes: `draft` (designed
and not, or not fully, built), `shipped`, `superseded`, or `abandoned`. A spec with no
`status` is current. `sessionmemory new spec --supersedes <old>` writes the replacement
and marks the old spec `superseded`, with `superseded_by` naming the new file.
`sessionmemory search --specs` leaves superseded and abandoned specs out unless asked
with `--include-retired`.

A search result shows a spec's summary: its frontmatter `summary`, else the first prose
paragraph of its goal or purpose section, else the paragraph directly under the `# `
title. Open every spec with a short paragraph there that says what the spec is for. For
a spec with neither a `summary` nor a goal section, that paragraph is what a search shows
and what a session decides by.

A runbook is a step-by-step procedure to follow by hand, such as configuring a service or
rotating a credential. It has its own folder so a procedure someone will run again is not
lost among plans for work that has already shipped.

A reference doc is a private document about the project that does not belong in its
repository, such as hosting settings, where each credential lives, or a data dictionary.
Public documentation stays in the repository, where it changes with the code it describes.

Runbooks and reference docs are named for their title alone, as `hosting.md`. Both are
edited in place for as long as they are true, so a date in the name would be wrong after
the first edit. A title whose name is already taken is refused rather than given a second
file, since two copies of one living doc drift apart.

`backlog.md` is a list of open work. Every top-level bullet with text is an open item,
whether or not it carries a size, a date, or a topic. The full shape, which
`sessionmemory new backlog` writes, is grouped under a heading for its commit type:

```markdown
# Backlog

## feat

- [M] cache the embedding model between reindex runs - 2026-09-02 [#index]
  - reindex builds the model once per field, which costs seconds on a large vault.

## decide

- [S] Should failed webhooks be retried? - 2026-09-02
```

The size is `S`, `M`, or `L`. The heading is one of `feat`, `fix`, `refactor`, `perf`,
`docs`, `test`, `build`, `ci`, or `decide`. `## decide` holds questions the user has to
answer before work can start, so a session sees them as a decision to ask for and not as
a task to begin. `sessionmemory new backlog` writes an item in the full shape, dated,
under its heading, and creates the file or the heading when either is missing. There is
no checkbox: finished work is deleted from the file, the same as work that will never
happen, and git history is the record of what was done. A session start reports how many
bullets the file holds, and nothing more. Indented bullets under an item are its detail,
the context someone needs to start the work, and are not counted. Delete them with the
item. A ticked `- [x]` line is not an open item either, and
`sessionmemory doctor` reports it.

## Local files

Some Claude Code files belong to you and not to the project: a `CLAUDE.local.md` with a
sandbox URL, which account to use, or where a credential lives, a skill that only you run,
a rule for how you like to work, and the permissions and plugins you approved for the
project. They must not reach the project's repository, so they
normally exist in one clone only. A second machine, a fresh clone, and a new git worktree
start without them.

The vault keeps one copy of each in the project's `local/` folder:

| Entry                 | In the checkout               | In the vault                       |
| --------------------- | ----------------------------- | ---------------------------------- |
| `CLAUDE.local.md`     | `CLAUDE.local.md`             | `local/CLAUDE.local.md`            |
| `skills/<name>`       | `.claude/skills/<name>/`      | `local/claude/skills/<name>/`      |
| `rules/<name>`        | `.claude/rules/<name>`        | `local/claude/rules/<name>`        |
| A path you adopt      | `.claude/agents`              | `local/claude/agents`              |
| `settings.local.json` | `.claude/settings.local.json` | `local/claude/settings.local.json` |

The vault folder is `claude/`, with no dot, so Finder, Obsidian, and `ls` show it. For
every entry except `settings.local.json`, each checkout holds an absolute symlink to the
vault copy. Claude Code loads a link as it
loads a regular file, and an edit made through Claude Code changes the vault copy. The
vault's remote carries the copies to your other machines. Nothing in `local/` is a page,
and nothing indexes, lists, or searches it. Record where a credential lives, never the
credential, because the vault is committed.

Each skill and each rule is linked on its own, not the whole `.claude/skills/` or
`.claude/rules/` folder. Git cannot track a file behind a symlinked folder, so per-entry
links are what let a skill that the project commits sit beside your private ones. A skill
or rule that git tracks is the project's, and the `local` commands leave it alone.

`sessionmemory local adopt` moves existing files into the vault. The plugin then
links every other checkout at session start. `sessionmemory local decline` keeps an
entry out of the vault for good. The vault records the name, so no checkout of the
project offers that entry again. Git ignores each link through the repository's
`info/exclude` file, which all worktrees of a clone share, so a link never reaches a
commit of the project.

`.claude/settings.local.json` is copied, not linked. Claude Code refuses to write through
a symlinked settings file, and it writes this file itself whenever you approve a
permission or install a plugin at local scope. So the checkout's copy and the vault copy
can each be the newer one. Nothing copies one over the other until you choose: at session
start the agent shows you what each copy has that the other lacks and asks which one to
keep. The whole copy you choose replaces the other. The two are never merged.

In a git worktree, Claude Code reads `.claude/settings.local.json` from the main
checkout, not from the worktree. The `local` commands do the same: they compare the
main checkout's copy with the vault copy, and `--keep-settings vault` writes into the
main checkout. A worktree never gets a copy of its own.

The vault copy of `settings.local.json` holds two placeholders, `{sessionmemory:home}`
and `{sessionmemory:checkout}`, in place of your home folder and the checkout's path.
When `local sync` writes the vault copy into a checkout, it puts that machine's paths
back. So a permission rule such as `Read(//Users/alex/.claude/plugins/**)` keeps working
on a machine where your home folder has a different name. Two copies that differ only in
those paths are the same copy. Upgrade sessionmemory on every machine that shares the
vault before you keep a settings copy on any of them. An earlier version copies the
placeholders into the checkout as text, and a rule that contains one matches nothing.

Every other entry is one file that each checkout reads through a link, so sessionmemory
cannot change the paths in it. In those files, write paths under `~` or relative to the
entry. `doctor` reports a path that names the home folder of another machine.

Three limits come from how Claude Code loads these files:

- A relative `@` import, such as `@./notes.md`, resolves from the vault folder, where the
  imported file does not exist. Claude Code also asks you to approve the import as an
  external file. Put the content into the file itself, or remove the import.
  `local adopt` and `doctor` report each relative import in `CLAUDE.local.md` and in the
  `.md` files of a rule.
- Claude Code treats a linked rule as an external import. It loads only after you approve
  the dialog "Allow external CLAUDE.md file imports?" once in each checkout. Until then a
  headless session skips the rule. A linked skill needs no approval.
- Claude Code reads its memory files and settings before `SessionStart` runs. A link that
  the hook creates loads from the next session. For `CLAUDE.local.md`, the hook adds the
  file's content to the injected block in the session that created the link. After you
  keep the vault's settings copy, start a new session before you approve anything.

A project folder does not need to be a git repository. A workspace folder that holds
several repositories side by side can be a registered project, and its local files work
the same way. A folder inside a project that is a git repository or a registered project
is its own project, so no entry of the outer project goes inside it. Claude Code reads a
`CLAUDE.local.md` from each parent folder, so a session inside such a repository also
loads the workspace's file, as it loads a `CLAUDE.md` there.

The commands find the `CLAUDE.local.md` at the project's root, and the entries directly
inside `.claude/skills/` and `.claude/rules/`, without being told. The root is the top
level of the git work tree, or the registered root of a folder outside git. Any other
private file or folder, such as a tool's config file in `.claude/`, becomes an entry when
you adopt it by its path. Its vault copy keeps the same path, with `.claude/` stored as
`claude/`. A folder holds no record of where an entry inside it starts, so
`local/entries.toml` lists each path adopted this way, and every checkout links the same
paths. See [`sessionmemory local`](cli.md#sessionmemory-local) for the commands.

## Logs

`logs/` is a second field. The end-of-session pass writes a page for a session that
left something git does not record: a decision and its reason that no spec holds, a fix
that was tried, a change made by hand outside the repository, or something an outside
party did. A session that only changed code gets no log, because its commits and pull
request record the work. A log has one `## Summary` section of short dated blocks.

The pass writes the page keyed on the session id, and it replaces the page's whole body
on every call. The page is titled for the date and clock time the session began, and the filename is
dated for the day the title names, so a session that crosses midnight is filed under the
day it started and two sessions on one day get two distinct names.
A session that you resume, or continue after a manual sweep, is swept again, so each
sweep resends the earlier summary blocks. The page's frontmatter names the computer that
ran the session as `machine`, since the session's transcript stays on that computer.
When the session was reachable from claude.ai, the frontmatter also holds its link as
`session_url`, so a reader can go from a log to the conversation behind it.

Logs are never injected into a session. Search them on request:

```bash
sessionmemory search "why did we reject ollama" --logs
```

## Deletion replaces status

A page that is wrong or spent is deleted. A page has no `draft`, no `active`, no
`superseded`, and no `archived`, so nothing has to be moved through a state machine and
nothing accumulates as a tombstone. Git holds the history, `sessionmemory delete` removes
the page and its index row together, and the plugin's next commit records the removal.

Specs are the exception. A spec is kept after its work ships, because it records why the
work took the shape it has, so a spec carries a status that says whether it still
describes the system.

## The index

Each field, and `specs/`, carries one SQLite file named for the embedding model that
filled it, such as `nomic-embed-text-v1.5.sqlite3`. It holds one row per file: the
filename, the frontmatter, the modification time, the sha256 of the file, and an
embedding. For a page of 8192 bytes or less, the embedding is of the whole file,
frontmatter included. For a longer page, the row embeds the first 8192 bytes, and a
second table, `chunks`, holds one embedding for each part of the page.

A spec is different. Specs average 14KB and reach 40KB, so a spec of any size has two
kinds of embedding. Its row embeds a derived text: its title, the text under its title, its
`summary`, its goal and purpose sections, its `## ` headings joined by `; `, and its
decision sections, cut at the last whole line within 8192 bytes. The `chunks` table also
holds one embedding for each heading-aligned part of the body, each led by the spec's
title and summary. A search matches the whole text of a spec, so a word that appears only
deep in a section is found. A search returns one hit per spec.

The index is derived and disposable. It is gitignored, it is never backed up, and
deleting it costs nothing:

```bash
rm ~/repos/my-vault/projects/invoice-api/learnings/*.sqlite3
sessionmemory reindex --cwd ~/repos/invoice-api
```

```
field      added  updated  removed  unchanged
learnings      1        0        0          0
logs           0        0        0          0
specs          0        0        0          3
total          1        0        0          3
```

Freshness is the sha256 of each file, so a page edited in any editor is re-embedded on the
next read. Every `sessionmemory search` refreshes the index it queries first, which means
a page written moments ago is found without anyone running `sessionmemory reindex`.
`sessionmemory reindex` exists for the case where you want that work done up front, and
`sessionmemory reindex --all` does it for every project in the vault at once, which is the
whole restore procedure after a `git clone`.

Changing the model changes the index filename, so two models never share a file and no
migration is needed.

## What a session receives

`sessionmemory session-context` prints one block: a fixed guidance section that says
how to read and write the vault, then the title of every learning the project holds, then
the name of every reference doc and every runbook, then a count of open backlog items by topic and a count of specs. No
summaries, no bodies, no triggers.

Specs are counted rather than listed because a spec outlives the work it describes. A
list of them is a changelog rather than open work, and it grows with every feature the
project ever shipped. The count says whether listing `specs/` is worth a call, and the
guidance says when to make it: before designing or changing a feature, since the file
names are dated topic slugs and a matching one holds a decision already made. Plans are
not mentioned at all. The tool that writes them manages them.

Reference docs are listed by name, because they are few and are edited rather than
accumulated. A session working on a deploy that sees `reference/hosting.md` knows to read
it, which a count would not tell it. Runbooks are listed for the same reason: a session
that is about to rotate a credential should see that a procedure for it exists.

When a project holds at least 10 learnings and was never reviewed, or was last reviewed
more than 30 days ago, one line under the titles suggests running `/sessionmemory:review`.
The guidance also tells a session how to find a path (`sessionmemory path <kind>`), that
a request to remember something goes through `sessionmemory new learning` and never the
agent's own memory files, and that the hooks commit the vault.

Titles rather than summaries, because injection is a push channel and must not grow into
the thing it is trying to save. For a project with 62 pages, titles cost roughly 400
tokens where titles and summaries would cost about 2,500.

Titles rather than nothing, because an agent does not reliably decide to search. An agent
that hits a failing test starts debugging, and it has no reason to believe that a past
session wrote anything down. Pushing titles trades recall for recognition: the agent
never has to generate the idea of searching, and only has to notice that a title matches
its situation. It is a weak guarantee, since it depends on a title happening to match,
and it is accepted as one.

Automatic prompt-time retrieval is deferred rather than rejected. A hook that embedded
each prompt and injected the nearest pages would remove the agent's decision entirely. The
threshold such a hook needs is already measured and applied: `sessionmemory search`
returns a page only when it stands out from the rest of its field, so a query that nothing
answers returns nothing. The rule and its measured numbers are in
[the search reference](cli.md#sessionmemory-search). `--json` prints each hit's distance.

## The memoryfield format

The pages follow the memoryfield format by Cal Paterson, described in
[his article](https://calpaterson.com/memoryfields.html) and defined in
[the memoryfield spec](https://github.com/calpaterson/memoryfield-spec). A field built
here satisfies the spec's requirements: a flat directory, conformant filenames, an index
named for the model code, and the file as the embedding input, cut at the spec's
8192-byte limit. `sessionmemory export`
writes a `.memoryfield.zip` that other tools reading the format can consume.

Index timestamps are the file modification time. The spec's committer-date rule covers a
field received through git, and these fields are read as local directories.

Two deviations from the format are deliberate. **The vector index is not committed.**
The spec says a field carries one. Here it is gitignored and rebuilt, because committing
a 768-dimension float32 blob for every page would churn git history on every write.
`sessionmemory export` builds a fresh index into the zip, so a distributed field does
carry one. **The index holds a second table.** A page longer than 8192 bytes, and every
spec, also has one vector per chunk in a `chunks` table, which the spec does not define.
A tool that reads only the `pages` table still gets a valid index.

`index.md` and `listing.md` are optional, and this vault writes neither. That is a choice
rather than a deviation. Nothing here is distributed as a field with an introduction, and
`sessionmemory session-context` pushes titles over a separate channel rather than cataloguing
them in a file.

Two more places differ from the design spec for this vault, and the code is the
authority: the registry file is `_system/registry.toml` rather than `projects.toml`, and
injection carries a count of open backlog items and a count of specs beside the learning
titles.

## See also

- [CLI reference](cli.md) for every command and its output.
- [The Claude Code plugin](plugin.md) for what writes pages automatically.
- [Vault health](vault-health.md) for what `sessionmemory doctor` reports.
