# sessionmemory

Durable memory for coding agents, one folder of searchable pages per project.

An agent starts every session knowing nothing about the last one. Yesterday's session
worked around a trap, rejected the obvious approach for a reason, and found the one flag
that makes a library behave. All of it ends with the session, and the next one works it
out again from nothing. `sessionmemory` keeps what a project learned and hands it back
when the next session starts. Each project keeps its own memory, and no page is ever
shared between projects.

| Part                       | What it is                                                                                         |
| -------------------------- | -------------------------------------------------------------------------------------------------- |
| The vault                  | Your knowledge as markdown pages, one folder per project                                           |
| The `sessionmemory` plugin | Claude Code hooks that feed a session at its start and record it at its end                        |
| The `sessionmemory` CLI    | Searches pages by meaning and by exact words, and creates them. Everything else is a file you edit |

The pages follow the memoryfield format by Cal Paterson, described in
[his article](https://calpaterson.com/memoryfields.html) and defined in
[the memoryfield spec](https://github.com/calpaterson/memoryfield-spec). Each project's
`learnings/` folder is one field in that format: a flat directory of markdown pages beside one
vector index file. You can export that folder, share it, or read it with any tool that
speaks the format.

## Requirements

- [uv](https://docs.astral.sh/uv/). It installs the CLI, and the plugin runs its hooks
  through it.
- Python 3.13 or 3.14. `uv` downloads one when none is installed.
- git. The vault is a git repository, and a project is registered by its git remote.
- Claude Code, to run the plugin. The CLI works on its own without it.

The first search downloads the `nomic-embed-text-v1.5` embedding model, about 520MB, and
caches it under `~/.cache/sessionmemory/models`. The plugin's end-of-session sweep runs
`claude -p`, which sends the session's transcript to the model. The only other network
access is the vault sync, which is off unless you turn on `vault.sync`.

## Install

Installation is three steps: the CLI, the plugin, and a vault for them to share.

### 1. Install the CLI

The CLI is published on PyPI. Install it as a tool, which puts `sessionmemory` on your
`PATH`:

```bash
uv tool install sessionmemory
```

To upgrade it later, run `uv tool upgrade sessionmemory`.

### 2. Install the Claude Code plugin

In Claude Code, add this repository as a marketplace and install the plugin from it:

```
/plugin marketplace add natelandau/sessionmemory
/plugin install sessionmemory@sessionmemory
```

The hooks run the `sessionmemory` from step 1 when its version is at or past the
plugin's own. Keep the two in step: after `/plugin update sessionmemory@sessionmemory`,
run `uv tool upgrade sessionmemory` as well. A plugin newer than the tool falls back to
a copy of the CLI it carries, in a Python environment of its own that the first such
session builds.

### 3. Create a vault

The vault is its own directory. Make it a git repository of its own, so your pages and
this code do not share a history. Then initialize it:

```bash
mkdir -p ~/repos/my-vault
cd ~/repos/my-vault
git init
sessionmemory init ~/repos/my-vault
```

`sessionmemory init` writes the three files a vault needs. A marker in `_system/vault.toml`
identifies the directory as a vault. A `.gitignore` keeps the derived index out of your
history. A README explains the layout to whoever opens the vault later. `sessionmemory init`
never overwrites a file, so you can run it again safely.

Then tell the CLI and the hooks where the vault is. Both read the same two places, in the
same order: the `SESSIONMEMORY_VAULT` environment variable, then `vault.root` in
`~/.claude/sessionmemory.toml`. Record the root in the file, since a session launched
from a GUI or an IDE does not read your shell profile:

```toml
[vault]
root = "~/repos/my-vault"
```

The variable wins when both are set, so exporting it in one shell points that shell at a
different vault without touching the file. The
[plugin documentation](docs/plugin.md#settings) lists every other key that file accepts.

Until a directory holds the marker that `sessionmemory init` writes, every command refuses
to touch it. The refusal protects you. If the root points at your home directory by
mistake, the first page written scatters a `projects/` tree into it.

Nothing commits the vault on a timer. The plugin commits it when a session starts and
again when a session ends, so a page reaches git within the session that wrote it.
Pushing that history to a remote stays yours to do, unless you turn on `vault.sync`. With
that setting, the plugin pulls and pushes the vault each session, so every machine you use
sees the same memory. See
[Syncing the vault between machines](docs/plugin.md#syncing-the-vault-between-machines).

> **Note:** To bring an existing directory of notes under the CLI, run
> `sessionmemory init --force ~/repos/my-vault` once. `--force` means only that the
> directory already has contents. Nothing existing is overwritten.

## Register a project

A project gets memory when its repository is registered. With the plugin installed, the
first session you open in a git repository with a remote registers it. The session begins with one
line that names the slug:

```
This repository was registered with the vault as project 'invoice-api'.
```

The slug comes from the git remote. There is nothing else to choose: no tags, no scope,
no note type.

Only a git repository with a remote is registered for you. A slug is permanent once pages
carry it. A session opened in your home directory or a scratch folder must not leave a
project named after it in the vault. To keep a repository or a folder out of the vault, add
it to your [exclude list](docs/plugin.md#excluding-folders). A repository with no remote
can be a project you registered on another machine. If you add a remote to a registered repository later, the
next command run in it records the remote, and other machines find the project by it. To
register a repository with no remote or a directory outside git, or to choose the slug
yourself, run the command once. The slug then comes from the directory name:

```bash
cd ~/repos/invoice-api
sessionmemory project register --cwd .
```

```
✓ registered 'invoice-api'
  └─ root: ~/repos/invoice-api
```

From then on, a session that starts in a registered repository receives that project's
memory. A session that ends hands its transcript to a background pass, which records what
was worth keeping.

## Search and write pages

The CLI does two things. It finds pages by meaning and by exact words, and it creates
pages. Reading and editing a page is a job for your editor or your agent's own tools.

```bash
sessionmemory search "stripe event delivered twice" --cwd .
```

```
~/repos/my-vault/projects/invoice-api/learnings/stripe-retries-a-webhook-for-72-hours-so-the-handler-must-be-idempotent.md
  Stripe retries a webhook for 72 hours, so the handler must be idempotent
  Stripe redelivers an unacknowledged webhook for up to 72 hours, so the handler records the event id and ignores a repeat.
```

A result is a path, a title, and a summary. A paraphrase finds the page, because search
compares the meaning of the query with the meaning of each page. A query that names an
exact identifier, such as the table name `webhook_events`, also finds a page that holds
that name when few pages do. A hit has to stand out from the rest of the project's
pages, so a query that nothing answers returns no results rather than the nearest pages.
Pass `--read` to print every hit in full.

Specs are searched the same way with `--specs`, which finds a design record by its title,
summary, and headings:

```bash
sessionmemory search "queue for rendering PDFs" --specs --cwd .
```

```
~/repos/my-vault/projects/invoice-api/specs/2026-10-13-render-invoice-pdfs-in-a-worker-pool.md
  Render invoice PDFs in a worker pool
  Rendering a large invoice PDF blocks the request thread. Render in a pool of worker processes instead of a queue.
```

```bash
sessionmemory new learning \
  --title "Stripe retries a webhook for 72 hours, so the handler must be idempotent" \
  --summary "Stripe redelivers an unacknowledged webhook for up to 72 hours, so the handler records the event id and ignores a repeat." \
  --cwd .
```

```
~/repos/my-vault/projects/invoice-api/learnings/stripe-retries-a-webhook-for-72-hours-so-the-handler-must-be-idempotent.md
```

The vault path is shortened to `~` here; the command prints absolute paths.

The command writes the frontmatter and prints the path. Write the body into that file,
or pass it with `--body-file`. The title is what every future session sees at its start,
and the summary is what a search result shows. Both state the fact and not the topic.

## What a session sees

`sessionmemory session-context` prints the block a session starts with. This is the block
for a project holding one learning, three specs, one reference doc, one runbook, and four
open backlog items:

```
## Using this vault

Durable memory for this project lives in a vault of markdown pages. Nothing below is
loaded for you: the titles show what the vault holds, each one `sessionmemory search` away.
The project's folder holds `learnings/` and `logs/`, searched by meaning and by exact
words, beside `specs/`, `runbooks/`, `reference/`, and `backlog.md`, ordinary files
you Read and Edit. `sessionmemory path <kind>` prints one path, where kind is project, learnings,
logs, specs, runbooks, reference, or backlog; `sessionmemory path --json` prints them all for a
script. Edit those files with the Edit tool, or with the literal
path `sessionmemory path <kind>` printed. A command such as
`B="$(sessionmemory path backlog)"; sed -i ... "$B"` is blocked on a protected branch,
because a safety hook cannot resolve a path that a command substitution sets.

  - Before assuming nothing was written down, search: `sessionmemory search "<words>"`
    prints each hit's path, title, and summary; `--read` adds every hit's whole page.
    Query with a few distinctive words (names, identifiers, flags, file names, error
    text), not a sentence: an exact identifier also finds a page holding it when few
    pages do. No hits means nothing is recorded; do not loosen the query.
  - Past sessions: `sessionmemory search "<words>" --logs`, for why something was decided, a
    fix already tried, a change made outside the repository, or what an outside party
    did. For what code changed and when, use `git log`.
  - Open work: `backlog.md`. Every top-level bullet is an open item, and the indented
    lines under it are its detail. The count below lists items by topic; read only the
    lines you need, such as `grep -n '#<topic>]' <backlog path>`, not the whole file.
    Items sit under a `## <kind>` heading (feat, fix, refactor, perf, docs, test, build,
    ci, decide), sized S, M, or L, in the shape
    `- [S] <imperative description> - <YYYY-MM-DD> [#topic]`. Add one with
    `sessionmemory new backlog --kind <kind> --size <S|M|L> --title "..." --topic <topic> --cwd .`,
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
    settled decision is not reopened: `sessionmemory search "<words>" --specs` matches each
    spec's whole text, and `--include-retired` adds superseded and abandoned specs.
    `sessionmemory new spec --title "..." --cwd .` creates one and prints its path. Open every
    spec with a short paragraph directly under the `# ` title saying what it is for. A
    search shows the frontmatter `summary`, else a goal or purpose section's first
    paragraph, else that opening one. Every spec carries a `status`: `draft`, `shipped`,
    `superseded`, or `abandoned`. Set `status: shipped` when its work ships; a spec with
    no frontmatter block gets one holding only `status`. Replace a spec with
    `sessionmemory new spec --title "..." --supersedes <old filename> --cwd .`, which marks
    the old one superseded.
  - Runbooks: `runbooks/` holds step-by-step procedures to follow by hand, such as
    configuring a service, rotating a credential, or recovering from an outage. Create
    every one with `sessionmemory new runbook --title "..." --cwd .`, which prints its path;
    never write one in another folder or the repository.
  - Reference: `reference/` holds this project's private docs, kept out of its
    repository, such as hosting settings, where each credential lives, or a data
    dictionary. Any it holds are listed below; before working in an area, read the one
    whose name matches. Edit a doc in place to keep it current. Create one with
    `sessionmemory new reference --title "..." --cwd .`, which prints its path. Public
    documentation stays in the repository.
  - The hooks commit the vault. Never commit it, and never tell the user vault changes
    are left uncommitted.
  - Learnings are captured at session end, not by you mid-session. When the user asks
    you to remember something about this project, or to keep a learning now, run
    `sessionmemory new learning --title "..." --summary "..." --cwd .`, never your own memory
    files; it creates the page and prints the path to write prose into. Title and
    summary state the fact, not the topic. Keep a learning under 8KB; put more detail in
    another learning.

## What this project knows

  - Stripe retries a webhook for 72 hours, so the handler must be idempotent

## Reference docs

  reference/hosting.md

## Runbooks

  runbooks/rotate-the-stripe-webhook-signing-secret.md

## Open work

  4 open backlog items, by topic: #webhooks 2, #billing 1, #invoices 1
  3 specs in specs/
```

A page body never enters that block, so its cost grows with the number of pages and not
with their length. The titles say what exists. `sessionmemory search` returns what they say.

## Add rules to your CLAUDE.md

The guidance block above tells a session how to read and write the vault. It does not
control where other skills and plugins write their files. A planning skill writes its
plans and specs to the path it chose for itself, often under the repository's `docs/`.
Rules in a `CLAUDE.md` file send that work to the vault.

Put the rules in your user file, `~/.claude/CLAUDE.md`, so that they apply in every
registered project. A project `CLAUDE.md` is committed with the code. Other contributors
read it, and they have no access to your vault.

Copy this block into the file:

```markdown
## Session memory

- Write every plan, spec, and design document into the sessionmemory vault, including
  the ones a skill or plugin generates. Create them with
  `sessionmemory new spec --title "..." --cwd .` and
  `sessionmemory new plan --title "..." --cwd .`. Never write them under the
  repository's `docs/`, which holds public documentation.
- Write every runbook (a step-by-step procedure to follow by hand) with
  `sessionmemory new runbook --title "..." --cwd .`.
- Keep documentation that describes the code and is safe to publish in the repository.
  Put private documentation about a project, such as hosting settings or where each
  credential lives, in the vault with `sessionmemory new reference --title "..." --cwd .`,
  and edit that file in place afterward.
```

If you use the CLI without the plugin, no hook injects the guidance block. Add this rule
to the same block, so that each session reads the guidance itself:

```markdown
- At the start of each session in a registered project, run
  `sessionmemory session-context --cwd .` and follow the guidance it prints.
```

## Get an agent's help with the vault

An AI agent can do the upkeep of the vault for you: fix what `sessionmemory doctor`
reports, clean up projects whose repository is gone, and keep the private files in step
with each checkout. To start, print a prompt and paste it into the agent:

```bash
sessionmemory --prompt
```

```
Help me manage my sessionmemory vault.

1. Run `sessionmemory --skill` and read all of it before doing anything else.
2. If this directory is in a registered project, ask whether to focus on it or on the whole vault.
3. Run `sessionmemory doctor --json`.
4. Give me an overview of that scope: one line per project with what doctor found there.
5. Ask what I want help with, and offer up to three suggestions from what you found.
   A project that looks retired, such as one whose checkout is gone and whose newest log
   is months old, is a fair suggestion to remove with `sessionmemory project remove`.
   Run it only after I agree.

Ask me before you delete, move, or overwrite anything.
```

`sessionmemory --skill` prints the guide that the agent reads. It explains the layout of
the vault, the registry, the commands, the fix for each `doctor` finding, and the rules
the agent obeys. One rule is that the agent asks you before it deletes, moves, or
overwrites a file. The guide covers the whole vault. If the agent starts in a registered
project, it asks whether to work on that project or on the whole vault.

## Documentation

| Page                                     | What it covers                                               |
| ---------------------------------------- | ------------------------------------------------------------ |
| [Concepts](docs/concepts.md)             | Pages, fields, the index, and the layout of a vault          |
| [CLI reference](docs/cli.md)             | Every command, its options, and its output                   |
| [The Claude Code plugin](docs/plugin.md) | The hooks, the sweep, every setting, and the slash commands  |
| [Vault health](docs/vault-health.md)     | What `sessionmemory doctor` reports, and what to do about it |

## Development

```bash
git clone https://github.com/natelandau/sessionmemory
cd sessionmemory
uv sync                  # install dependencies
uv run duty lint         # ruff, ty, typos, yamllint, shellcheck, prek
uv run duty test         # pytest with coverage
```

`CLAUDE.md` records the conventions this project holds itself to.

## License

MIT. See [LICENSE](LICENSE).
