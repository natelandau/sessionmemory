# Managing a sessionmemory vault

The sessionmemory vault holds a coding agent's durable memory as markdown. This guide
covers managing the vault as a whole for a person: its projects, its health, its indexes,
and its private files. Writing memory during a coding session and the plugin's
`/sessionmemory:*` slash commands are out of scope; they have their own instructions.

## Rules

- Work on the whole vault unless the person names one project. If the current directory
  belongs to a registered project (`sessionmemory project --json` exits 0), ask whether
  to focus on that project or on the whole vault before you report anything.
- Never run `sessionmemory init`; it is the person's bootstrap command. If no vault is
  configured, say so and stop.
- Ask before anything that removes, moves, or overwrites content: deleting a file,
  editing or removing a registry entry, renaming or splitting a page, rewriting logs, and
  any `sessionmemory local` command other than `status`. Say what will change, then wait
  for a yes. This covers every "Ask first" below.
- Before any delete, run `git status` in the vault. If earlier work is uncommitted, tell
  the person and wait for them to commit it, since git history is the only way to
  recover a deleted file.
- The CLI creates, searches, and reports. It never repairs. Make each fix with your own
  file tools, then run `sessionmemory doctor --json` again to confirm it.
- Add `--json` to every command whose output you parse. JSON output is never styled.
- Never write a credential into the vault; it is a committed git repository. Record where
  the credential lives instead.
- Never commit, pull, push, or rebase the vault. With the sessionmemory plugin installed,
  its hooks commit at session start and end, and with `[vault] sync` on they also pull and
  push. Without the plugin, this is the person's job.
- If the session opens with "Vault sync stopped", tell the person before other vault
  work. The notice names what to fix; fixing it is theirs.

## Find the vault

The CLI reads `SESSIONMEMORY_VAULT`, then `[vault] root` in
`~/.claude/sessionmemory.toml`. The variable wins when both are set. Inside a registered
checkout, `project_dir` in `sessionmemory project --json` output is
`<vault>/projects/<slug>`. Never take the vault's location from `doctor` output: a clean
vault reports no findings, and so no paths.

## Vault layout

```
<vault>/
  _system/vault.toml                 marks the directory as a vault
  _system/registry.toml              registered projects: slug, git remotes, review date
  projects/<slug>/
    learnings/<name>.md              a field: one fact per page, searched by meaning and exact words
    logs/<date>-<time>.md            a field: past sessions git does not record
    specs/<date>-<name>.md           one design record per feature, indexed for search
    plans/<date>-<name>.md           scratch, never committed
    runbooks/<name>.md               step-by-step procedures to follow by hand
    reference/<name>.md              private docs about the project
    backlog.md                       open work, one top-level bullet per item
    local/                           private files linked into each checkout
    */<model>.sqlite3                search indexes: derived, gitignored, disposable
```

A project's files are found by its slug only. Nothing is shared between projects, and no
command searches across projects.

## Projects and the registry

`_system/registry.toml` holds one table per project:

```toml
[projects.invoice-api]
remotes = ["github.com/acme/invoice-api"]
reviewed = "2026-10-01"
```

The vault syncs between machines, so checkout paths stay out of it. Each machine keeps
its own in `~/.local/state/sessionmemory/roots.toml` (under `$XDG_STATE_HOME` when set),
one table per vault path, mapping slug to checkout root.

- `sessionmemory project --json --cwd <dir>` shows which project owns a directory, and
  every vault path for it.
- `sessionmemory project register --cwd <dir>` registers a directory. The plugin does
  this at session start for a git repository with a remote, so run it by hand only for a
  repository with no remote, a folder outside git, or to choose a slug with `--slug`.
- `sessionmemory project mark-reviewed --cwd <dir>` records today as the date the
  project's learnings were last reviewed.
- To list every project, read `registry.toml`, and list `projects/` too: a folder there
  with no registry entry is left behind by a project that was unregistered.
- A project whose checkout moved: a git repository with a remote needs nothing, since
  the first command run in it records the new root. Otherwise run
  `sessionmemory project register --slug <slug> --cwd <dir>` in the new location.
- A project that is gone for good: only when the person asks to remove it by name, run
  `sessionmemory project remove <slug> --yes --json` from outside its checkouts and its
  vault folder. It deletes the registry entry, this machine's root, and all of
  `projects/<slug>/`. Git history keeps only committed files, and never `plans/`, so tell
  the person their plans go for good. If it refuses because a checkout or git worktree
  has entries linked into the vault, list them for the person, who replaces each link
  with a real file. If it refuses
  a folder it cannot delete, report the path. If it warns that the checkout still exists,
  tell the person a session opened there registers it again, unless they add the folder
  to the exclude list first.
- A slug is permanent once pages carry it. Renaming one is manual work.

### Excluded folders

`[projects] exclude` in `~/.claude/sessionmemory.toml` lists folders the person keeps out
of the vault, on this machine only. A plain path covers that folder, or the whole
repository when it is a repository's main checkout. A path ending in `/**` covers the
folder and everything below it.

- `sessionmemory project --json --cwd <dir>` reports `excluded`, and `project register`
  refuses an excluded folder, naming the entry that matched. For a registered folder the
  `exclude` finding in `sessionmemory doctor` names it too. Tell the person which entry
  matched and stop. Never edit the list, or register a parent or another copy of the
  folder, to get past it.
- Edit the list only when the person asks to exclude or include a folder. Never write an
  excluded path into the vault: the vault syncs to a remote.
- `exclude_problems` names each entry that cannot be used. While there is one, no folder
  can be registered. Show the person the line and ask what the entry was meant to be.
- No command adds a remote or records a root for an excluded folder, nor for any folder
  while `exclude_problems` names an entry.
- A session opened in an excluded folder is never swept, even if it moves to another
  folder, and neither is one that ends in an excluded folder. To record work in another
  folder, the person opens a session there.
- Excluding a registered folder deletes nothing. Its pages stay readable with commands run
  by hand, and only `project remove` deletes them.

### Setting up a project on another machine

- A git repository with a remote needs nothing. The first command run in it finds the
  project and records this machine's root.
- A registered repository that gains a remote needs nothing. The next command run in it
  adds the remote to `registry.toml`, unless another project lists that remote, or the
  project lists remotes and the checkout shares none of them, or the
  [exclude list](#excluded-folders) prevents it. Edit a project's `remotes` by hand only to
  resolve one of the first two, which `doctor` reports, after the person decides.
- A directory `sessionmemory project --json --cwd <dir>` reports unregistered, including
  a git repository with no remote, which the plugin never registers: read
  `registry.toml` before registering. If a slug matches the directory's name or its
  remote's name, tell the person it can be the same project registered on another
  machine, and recommend `sessionmemory project register --slug <slug> --cwd <dir>`,
  which connects the directory to that project.
- Connect only after the person says yes. Never register a second slug for the same
  project: its pages would split across two folders.
- If `project register` fails and its message names a `--slug` command, show that line
  to the person and ask.

## Pages

A learnings page has frontmatter with `title`, `uuid`, `summary`, `created`, and
`updated`, then a prose body. The title is what a session sees at its start, and the
summary is what a search shows, so a page missing either one cannot be found. Logs pages
can have no frontmatter. Rules for a page in `learnings/` or `logs/`:

- A filename is lowercase ASCII letters, digits, and hyphens, starting and ending with a
  letter or digit. Any other name is not a page: it is never indexed or searched.
- A learning is at most 8192 bytes, because it holds one fact. More detail is a second
  learning with its own title and summary. A log has no size limit, and its whole text is
  searchable.
- Dates in frontmatter are quoted: `created: '2026-09-02T10:00:00Z'`.
- A page that is wrong or out of date is deleted, not marked. Pages have no status.

A spec is the one file with a status: `draft`, `shipped`, `superseded`, or `abandoned`,
or no status, which means current. A superseded spec names its replacement with
`superseded_by: <filename>`.

`backlog.md` has no checkboxes. Every top-level bullet is an open item, and indented
bullets under it are its detail. Finished work is deleted with its detail, never ticked.
A manual check for the user to run and a note to add to a spec, CLAUDE.md, or other
agent instructions are not backlog items.

## Commands for managing the vault

| Command                                            | Use it to                                                                |
| -------------------------------------------------- | ------------------------------------------------------------------------ |
| `sessionmemory doctor --json`                      | Report everything off in the vault. Never edits.                         |
| `sessionmemory reindex --all --json`               | Bring every project's indexes up to date.                                |
| `sessionmemory reindex --cwd <dir> --json`         | Bring one project's indexes up to date.                                  |
| `sessionmemory delete <file>...`                   | Delete vault files and their index rows. Ask first.                      |
| `sessionmemory project remove <slug> --yes --json` | Remove a retired project and its folder. Ask first.                      |
| `sessionmemory search "<words>" --cwd <dir>`       | Find learnings by meaning and by exact words. Add `--logs` or `--specs`. |
| `sessionmemory path --json --cwd <dir>`            | Print every vault path for one project.                                  |
| `sessionmemory export --cwd <dir>`                 | Write a project's learnings as a `.memoryfield.zip`.                     |
| `sessionmemory local status --json --cwd <dir>`    | Compare a checkout's private files with the vault.                       |

Commands other than `doctor`, `delete`, `project remove`, and `reindex --all` act on one
project, chosen by `--cwd`, a directory inside that project's checkout. Run
`sessionmemory <command> --help` for every option.

`delete` has no confirmation prompt and no dry run, so the person's yes is the only check.

## Doctor findings and their fixes

`sessionmemory doctor --json` prints a list of findings, each with `check`, `path`,
`message`, and `project`. `path` is empty for a finding that names no file, and `project`
is empty for a finding about the vault itself. Every finding is a suggestion, and the
command always exits 0.

| Check         | What is wrong                                           | Fix                                                                        |
| ------------- | ------------------------------------------------------- | -------------------------------------------------------------------------- |
| `filename`    | A page's name breaks the filename rule                  | Rename the file to a conforming name.                                      |
| `size`        | A learning is over 8192 bytes                           | Split it into two learnings, each with a title and summary.                |
| `frontmatter` | Frontmatter cannot be parsed, or lacks title or summary | Correct the block. Write a missing title or summary from the body.         |
| `datetime`    | A frontmatter date is unquoted                          | Quote the value.                                                           |
| `project`     | This machine's root for a project no longer exists      | Ask: moved or gone? See the registry section.                              |
| `project`     | `roots.toml` holds a root for a slug the registry lacks | Delete that line from this machine's `roots.toml`.                         |
| `project`     | A checkout has a remote its registry entry lacks        | Run `sessionmemory project --cwd <root>`, which adds it.                   |
| `project`     | A checkout has a remote another project lists           | Ask which project keeps it; remove it from the other (git or registry).    |
| `project`     | A checkout shares no remote with its project's entry    | Ask: moved host (add remote to entry) or other repo (drop root, register). |
| `registry`    | `registry.toml` or `roots.toml` cannot be read          | Fix the named file by hand. Every other command fails until then.          |
| `exclude`     | A registered project's folder is on the exclude list    | Ask: remove the project from every machine, or drop the entry? Never choose. |
| `exclude`     | An entry in the exclude list cannot be used             | Ask what the entry was meant to be. No folder registers until it is fixed. |
| `backlog`     | A backlog line is ticked `- [x]`                        | Delete the line and its detail.                                            |
| `reference`   | A file names a vault file that does not exist           | Correct the name, write the missing file, or remove the mention.           |
| `spec`        | A spec's `status` or `superseded_by` is not usable      | Set a valid status, or name the real replacement spec.                     |
| `index`       | An index is behind its files, from an older version, or cannot be opened | Run `sessionmemory reindex --all`.                                         |
| `local`       | A private file or its link has a problem, or a file names another machine's home | Follow the remedy in the message. Ask before moving or overwriting a file. |
| `doctor`      | A check itself failed                                   | Report the message. The other checks still ran.                            |

When a finding's message names a remedy, follow the message over the table.

Report findings grouped by project, in this order: `filename`, `frontmatter`, and `size`
first, since they hide memory from search, then `registry` and `project`, then the rest.
Fix them in the order the person picks.

## Private local files

Each project's `local/` folder holds files that must never reach the project's
repository: `CLAUDE.local.md`, private skills under `.claude/skills/`, private rules under
`.claude/rules/`, other paths adopted by name, and `.claude/settings.local.json`. Each
checkout holds an absolute symlink to the vault copy, ignored through git's
`info/exclude`. The settings file is copied, not linked, and the person picks which copy
wins. In a git worktree the checkout's settings copy is the main checkout's, the one
Claude Code reads there.

- `sessionmemory local status --json --cwd <dir>` reports each entry's state. It changes
  nothing.
- `sessionmemory local sync --cwd <dir>` creates missing links and replaces broken ones.
  Without a terminal it asks nothing and reports what is still pending.
- `sessionmemory local adopt <entry> --cwd <dir>` moves a checkout's file into the vault
  and links it back.
- `sessionmemory local decline <entry> --cwd <dir>` records that an entry stays out of
  the vault, so nothing offers it again.
- `sessionmemory local sync --keep-settings checkout|vault --cwd <dir>` writes one
  settings copy over the other. Show the person the difference that `local sync` reports
  and let them choose.

The vault's settings copy holds `{sessionmemory:home}` and `{sessionmemory:checkout}` in
place of the home folder and checkout path; `local sync` fills them in on each machine.
Every other entry is one file shared by every machine, so in a file under `local/` write
paths under `~` or relative to the entry, never an absolute home path. A `local` finding
that names another machine's home folder is fixed by editing that path.

## The index

Each field, and `specs/`, has one SQLite index file named for the embedding model. It is
derived from the markdown and safe to delete. `sessionmemory search` refreshes the index
it reads, so a stale index is never wrong for long. A search matches pages by meaning
and by exact words, so a query naming an identifier, flag, file name, or error text also
finds a page holding it when few pages do. A spec search matches the spec's whole text,
and each hit shows the spec's summary. Each `search --json` hit has `path`, `title`,
`summary`, `distance`, and `matched_by`: a list holding `meaning`, `words`, or both. With
`--specs` a hit also has `status`, and with `--read` it also has `content`. After
cloning a vault, or when `doctor` reports an index problem, run
`sessionmemory reindex --all`.

## Settings

Settings live in `~/.claude/sessionmemory.toml`, and a project can override any key
except `vault.sync` and `projects.exclude` in `<checkout>/.claude/sessionmemory.toml`.
Every key is optional.

| Key                | Default | What it does                                             |
| ------------------ | ------- | -------------------------------------------------------- |
| `vault.root`       | unset   | Where the vault is                                       |
| `projects.exclude` | `[]`    | Folders kept out of the vault                            |
| `inject.enabled`   | `true`  | Show the vault's titles at session start                 |
| `sweep.enabled`    | `true`  | Record each session into the vault when it ends          |
| `local.link`       | `true`  | Link private files into the checkout at session start    |
| `log.level`        | `info`  | The plugin's log level: debug, info, warning, error, off |

To turn off the automatic sweep for one session, start it with
`SESSIONMEMORY_SWEEP_ENABLED=false` in its environment. Suggest this for sessions that an
agent opens to do parts of a larger job. The sweep already skips subagents and `claude -p`
runs.

When a sweep fails, such as on a rejected API key or a spend limit, the project's next
session starts with a notice naming the failed session. The sweep is tried again when a
later session in that project ends, unless it used tokens before it failed. To record it now, the
person runs `claude --resume <session id>` in its folder, then `/sessionmemory:sweep`. A
session with the automatic sweep turned off neither shows the notice nor retries.

The plugin's hooks write their own log. To find it, run `hooks/vault-path.py --log` from
the plugin's install folder under `~/.claude/plugins/cache/`.

## Suggestions to offer

When the person asks what is worth doing, look for:

- Doctor findings, grouped and ordered as in the doctor section.
- Registered projects whose checkout is gone, and project folders with no registry entry.
- An unregistered directory whose name matches a registered slug: offer to connect it.
- A project with 10 or more learnings whose `reviewed` date is missing or more than 30
  days old. Suggest the person run `/sessionmemory:review` in that project.
- A long `backlog.md`. Suggest the person run `/sessionmemory:backlog` in that project.
- Index problems across projects, fixed by one `sessionmemory reindex --all`.
