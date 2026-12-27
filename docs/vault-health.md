# Vault health

`sessionmemory doctor` reads every project in the vault and reports what is off. It never
edits a file, and it always exits 0. If a check stops with an error, `doctor` reports it
as a `doctor` finding that names the check, and runs the other checks.

```bash
sessionmemory doctor
```

```
8 suggestions
invoice-api
  filename   learnings/Bad Name.md
             not lowercase ascii letters, digits, and hyphens
  size       learnings/an-oversized-page.md
             10044 bytes; a learning holds one fact, split it, the limit is 8192
  datetime   learnings/an-undated-page.md
             created, updated: unquoted; quote the value
  backlog    backlog.md
             line 15: ticked; finished work is deleted, not ticked
  reference  specs/2026-10-13-move-pdf-rendering-to-a-worker-queue.md
             line 8: names runbooks/deploy-the-worker.md, which does not exist
  spec       specs/2026-10-13-export-invoices-as-ubl-2-1-xml.md
             status 'wip' is not one of draft, shipped, superseded, abandoned
  index      learnings
             index is behind its pages; run: sessionmemory reindex
old-service
  project    root ~/repos/old-service does not exist
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Findings are grouped under the project they concern, and each one names its check, its
path, and the message. A path in the vault is relative to the project's folder in the
vault. A path in a checkout is printed whole, since a project can have more than one
checkout. A finding about the vault itself, such as an unreadable registry, is grouped
under `(vault)`. The home directory is shortened to `~` here; the command prints absolute
paths.

The last line points to [`sessionmemory --prompt`](cli.md#sessionmemory---prompt-and---skill),
which prints a prompt that has an AI agent work through the findings with you.

A clean vault says so:

```
✓ nothing to report
```

`--json` prints the same findings as a list of `check`, `path`, `message`, and
`project`. `path` is absolute, except for the `project` check, where it is the project's
slug, and it is empty for a finding that names no file. `project` is empty for a finding
about the vault itself:

```json
[
  {
    "check": "filename",
    "path": "~/repos/my-vault/projects/invoice-api/learnings/Bad Name.md",
    "message": "not lowercase ascii letters, digits, and hyphens",
    "project": "invoice-api"
  }
]
```

## The checks

Each finding names the check that produced it. A `doctor` finding means that a check
stopped with an error. It is described at the top of this page.

### `filename`

A markdown file in a field or in `specs/` carries a name outside the format's alphabet:
lowercase ASCII letters, digits, and hyphens, starting and ending with a letter or a
digit.

Rename the file. Until then it is not a page: it is never indexed, never searched, and
never listed at session start. A spec with such a name is never searched by
`sessionmemory search --specs` and never counted at session start.

### `size`

A learning is larger than 8192 bytes. A learning holds one fact, so a learning this
long probably holds more than one. Logs have no size limit, and `doctor` never reports a
log.

Split the learning into two learnings. Each one gets its own title and summary, which is
what search and injection show.

### `frontmatter`

A page's frontmatter cannot be parsed, or a learnings page has no `title` or no
`summary`, or the file is not valid UTF-8.

Open the file and correct the block. A learnings page needs both fields: the title is
what a session sees at its start, and the summary is what a search result shows, so a
page missing either one is memory nobody can find. A logs page with no frontmatter block
at all is fine and is not reported.

### `datetime`

A page's frontmatter carries a bare date or datetime, one written without quotes.

```
1 suggestion
invoice-api
  datetime  learnings/an-undated-page.md
            created, updated: unquoted; quote the value
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Quote the value: `created: '2026-09-02T10:00:00Z'`. The format requires it because a YAML
1.1 parser types a bare datetime and a YAML 1.2 parser leaves it a string, so what the
page says would depend on which one reads it. Every page this CLI writes is quoted; a
page edited by hand can lose the quotes. A block that cannot be parsed at all is
reported by the `frontmatter` check instead.

### `project`

The check reads the project roots of the machine it runs on. Each machine keeps these
roots in its own `roots.toml`, outside the vault, so a project with no checkout on this
machine is not a finding.

A project's root on this machine no longer exists:

```
1 suggestion
old-service
  project  root ~/repos/old-service does not exist
For an AI agent's help, paste the output of: sessionmemory --prompt
```

If the repository moved and has a git remote, run any command in the new location. The
command records the new root. For any other project, run
`sessionmemory project register --slug old-service` in the new location. If the
repository is gone for good, remove the project and its folder with
`sessionmemory project remove old-service`. See
[`project remove`](cli.md#sessionmemory-project) for what it deletes.

This machine records a root for a slug that the registry does not hold, for example
after you deleted the project on another machine:

```
1 suggestion
old-service
  project  this machine records root ~/repos/old-service for a
           project the registry does not hold
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Delete the `old-service` line from `~/.local/state/sessionmemory/roots.toml`. If
`$XDG_STATE_HOME` is set, the file is `$XDG_STATE_HOME/sessionmemory/roots.toml`.

A project's checkout on this machine has a git remote that the registry does not list,
for example a remote added after the project was registered:

```
1 suggestion
invoice-api
  project  checkout ~/repos/invoice-api has remotes the registry lacks:
           github.com/acme/invoice-api; run: sessionmemory project --cwd
           ~/repos/invoice-api
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Run the command the finding names. It adds the remote, and a clone of the repository on
another machine then finds the project. Any command that works with the current project,
such as `search` or `new`, adds it too. No command adds a remote for an
[excluded](plugin.md#excluding-folders) checkout, or for any checkout while the exclude
list has an entry that cannot be used, and `doctor` does not report this finding then.

A project's checkout shares none of the remotes that the registry lists for the project,
for example after the repository moved to another host:

```
1 suggestion
invoice-api
  project  checkout ~/repos/invoice-api shares no remote with project 'invoice-api',
           which lists gitea.example.org/acme/invoice-api, so its remotes
           github.com/acme/invoice-api are not added; if the repository moved, add them
           to the project's remotes in _system/registry.toml; if it is a different
           repository, delete the invoice-api line from this machine's roots.toml and
           register it
For an AI agent's help, paste the output of: sessionmemory --prompt
```

The CLI does not add these remotes, because a different repository cloned into the
project's folder looks the same. If the repository moved, add the remote to the
project's `remotes` list in `_system/registry.toml`. If the folder holds a different
repository, delete the project's line from this machine's `roots.toml`, then run
`sessionmemory project register --cwd .` in the folder.

A project's checkout has a git remote that a different project lists:

```
1 suggestion
invoice-api
  project  checkout ~/repos/invoice-api has remote github.com/acme/payments, which
           project 'payments' lists, so commands in this checkout can resolve to
           'payments'; remove the remote from the project that should not have it, in
           the checkout or in _system/registry.toml
For an AI agent's help, paste the output of: sessionmemory --prompt
```

A remote identifies one project, so the CLI does not add this remote. Until you correct
it, commands in this checkout can use the memory of the other project. Decide which
project the remote belongs to. If the checkout must not have it, remove it with
`git remote remove`. If the other project must not list it, delete it from that
project's `remotes` in `_system/registry.toml`. The next command run in the checkout
then adds the remote to its own project.

### `registry`

The vault's `_system/registry.toml` cannot be read. The finding is grouped under
`(vault)`:

```
1 suggestion
(vault)
  registry  registry is not valid TOML: Expected ']' at the end of a table
            declaration (at line 1, column 22)
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Correct the file by hand. While the registry is unreadable, no directory resolves to a
project, and every other command fails.

The check also reports this machine's `roots.toml` when it cannot be read, and names the
file with its full path. Each machine keeps that file outside the vault, at
`~/.local/state/sessionmemory/roots.toml`, or under `$XDG_STATE_HOME` when that variable
is set. Correct it by hand, or delete a line that is wrong: a git repository with a
remote records its root again the next time a command runs in it.

### `exclude`

A project's folder on this machine is on your
[exclude list](plugin.md#excluding-folders), but the project is still registered:

```
1 suggestion
invoice-api
  exclude  ~/repos/invoice-api
           excluded by '~/repos/invoice-api' in [projects] exclude of
           ~/.claude/sessionmemory.toml, but still registered; to delete its pages for
           every machine that shares the vault, run: sessionmemory project remove
           invoice-api; to keep using it, delete the entry
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Sessions in the folder receive no memory and are not swept, but the project's pages stay
in the vault. The [`local`](#local) check does not read an excluded checkout.

> **CAUTION:** `sessionmemory project remove` deletes the project for every machine that
> shares the vault. If you use the project on another machine, leave it registered.

The check also reports each entry in the list that cannot be used:

```
1 suggestion
(vault)
  exclude  ~/.claude/sessionmemory.toml: [projects] exclude entry 'repos/invoice-api' is
           not an absolute path
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Until you correct the entry, no folder can be registered on this machine.

### `backlog`

A top-level bullet in a project's `backlog.md` is ticked as `- [x]`. Every other
top-level bullet with text counts as an open item at session start, whether or not it
carries a size, a date, or a topic.

```
1 suggestion
invoice-api
  backlog  backlog.md
           line 15: ticked; finished work is deleted, not ticked
For an AI agent's help, paste the output of: sessionmemory --prompt
```

A ticked `- [x]` line is finished work. Delete it: the backlog has no checkbox, and git
history is the record of what was done. You can also run `/sessionmemory:backlog`, which
deletes ticked lines before it triages, together with their detail. Indented bullets under
an item are its detail and are not reported.

### `reference`

A spec, runbook, reference doc, or learning names a vault file that does not exist, such
as `runbooks/deploy-the-worker.md` or `specs/2026-09-03-export-invoices.md`. Only a
mention that starts the line or follows whitespace, a backtick, a quote, `(`, `[`, or `<`
counts, and the mention ends at `.md`, so a repository path like `docs/specs/x.md`, a
placeholder like `specs/<slug>.md`, and a longer extension like `specs/x.mdx` do not.

```
1 suggestion
invoice-api
  reference  specs/2026-10-13-move-pdf-rendering-to-a-worker-queue.md
             line 8: names runbooks/deploy-the-worker.md, which does not exist
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Either the file was renamed or deleted, or it was never written. Correct the mention to
the real name, write the missing page, or delete the sentence that points at it. A mention
of a plan is never reported, since plans are scratch and may be gone by design.

### `spec`

A spec's `status` or `superseded_by` is not usable, or its frontmatter cannot be read.
This run covers a vault holding one spec of each kind and one healthy spec:

```
5 suggestions
invoice-api
  spec  specs/2026-10-13-cache-tax-rates-per-region.md
        superseded_by '2026-10-13-no-such-spec.md' names no spec in specs/
  spec  specs/2026-10-13-export-invoices-as-ubl-2-1-xml.md
        status 'wip' is not one of draft, shipped, superseded, abandoned
  spec  specs/2026-10-13-move-pdf-rendering-to-a-worker-queue.md
        superseded without superseded_by
  spec  specs/2026-10-13-retry-failed-pdf-renders.md
        superseded_by names this spec
  spec  specs/2026-10-13-send-payment-reminders.md
        frontmatter cannot be parsed; status ignored
For an AI agent's help, paste the output of: sessionmemory --prompt
```

- **`status 'wip' is not one of ...`**: the status is not `draft`, `shipped`,
  `superseded`, or `abandoned`. Change it to the one that fits, or delete the key, since a
  spec with no status counts as current.
- **`superseded without superseded_by`**: the spec says a newer spec replaced it and does
  not name which. Add `superseded_by: <filename>`, or run
  `sessionmemory new spec --supersedes <old>` next time, which writes both keys.
- **`superseded_by '...' names no spec in specs/`**: the named file was renamed, deleted,
  or mistyped. Correct the name to the real file.
- **`superseded_by names this spec`**: the spec names itself as its replacement. Name the
  spec that replaced it.
- **`frontmatter cannot be parsed; status ignored`**: the frontmatter block is not valid
  YAML, so its `status` is never read and the spec counts as current. Fix the block. Until
  then, search leaves the whole block out of what it embeds and shows, and finds the spec
  from its `# ` title, its opening text, and its headings.

A spec with `superseded_by` set and no `status: superseded` is not reported. A spec with
no frontmatter block at all is current and is not reported.

### `index`

A field's index file, or the one in `specs/`, cannot be opened as a database, it
disagrees with the files beside it, or an earlier version of sessionmemory built it.

Run `sessionmemory reindex --cwd <your repo>`, or `sessionmemory reindex --all` when more
than one index is reported. The index is derived and disposable, so deleting the
`*.sqlite3` file in the folder and reindexing has the same effect.
`sessionmemory search` refreshes the index it queries, so this finding usually means a
field nobody has searched since its pages changed or since sessionmemory was upgraded.

### `local`

A file in a project's `local/` folder has a problem, or a checkout's link to it does. A
local file, or either copy of `settings.local.json`, can also name the home folder of
another machine. The check runs for each project, and for each entry that the vault holds (see
[Local files](concepts.md#local-files)).

A `CLAUDE.local.md` directly in the project's vault folder, outside `local/`, is at its
old path:

```
1 suggestion
invoice-api
  local  CLAUDE.local.md
         CLAUDE.local.md is at its old path; run local sync to move it into local/
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Run `sessionmemory local sync`. It moves the file into `local/`. If `local/` already holds
a different copy, the finding says so:

```
1 suggestion
invoice-api
  local  CLAUDE.local.md
         CLAUDE.local.md is at its old path and differs from ~/repos/my-vault/projects/invoice-api/local/CLAUDE.local.md; keep one of them, delete the other, then run local sync
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Keep the copy you want, delete the other one, then run `sessionmemory local sync`.

An entry in `local/` that does not have the shape of its kind is never linked. Examples
are a file among the skills, which must be folders, and a folder at
`local/CLAUDE.local.md`:

```
1 suggestion
invoice-api
  local  local/claude/skills/notes.md
         skills/notes.md in the vault is not a folder; fix or remove it in the vault
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Move the file into a skill folder, or delete it. Until then, `sessionmemory local sync`
reports a conflict for it and exits 1.

A skill or rule folder in the vault that holds a `.git` folder is a separate repository.
Git records it in the vault as a reference to that repository, not as its files, so a
second machine gets an empty folder:

```
1 suggestion
invoice-api
  local  local/claude/skills/deploy-check/vendor/.git
         skills/deploy-check holds a git repository, which the vault commits as an embedded repository rather than its files; move it out of the vault
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Move the repository out of the vault, and clone it again where you need it.
`sessionmemory local adopt` refuses a folder like this.

`local/entries.toml` lists the paths that you adopted by name. A listed path with no
vault copy cannot be linked:

```
1 suggestion
invoice-api
  local  local/claude/review.toml
         .claude/review.toml is listed in entries.toml but the vault holds no copy; remove the line from entries.toml
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Delete the line from `entries.toml`, or adopt the file again from a checkout that still
has it.

A file or folder in `local/` that no entry names is never linked. The check reports the
highest such path once, not each file inside it:

```
1 suggestion
invoice-api
  local  local/notes
         notes in the vault is not an entry; adopt it again from a checkout, or add its path to entries.toml
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Add its checkout path to `entries.toml`, or delete it. A concurrent `local adopt`
in two sessions can drop one path from `entries.toml` and leave its copy behind like
this. The check also reports an `entries.toml` that is not valid TOML, a `paths` value
that is not a list of strings, and each line that names a path that `local adopt` refuses.
A line whose path is inside a folder that is a git repository or a registered project is
also reported, because that folder is its own project. If a link to the vault copy is
still at that path, the finding tells you to delete it.

`local/declined.toml` lists the entries that you declined. The check reports a file that
is not valid TOML, and each line that is not an entry name. At the project's root on this machine, it
also reports a declined entry that the checkout does not hold:

```
1 suggestion
invoice-api
  local  local/declined.toml
         skills/deploy-check is declined in declined.toml but this checkout has no copy; remove the line if no other checkout has it
For an AI agent's help, paste the output of: sessionmemory --prompt
```

If no other checkout or machine holds the entry, delete the line. The line does no harm
if you keep it. The check never deletes it, because the entry can still exist in a
checkout that the check cannot see.

A relative `@` import in `CLAUDE.local.md` or in a `.md` file of a rule cannot load,
because Claude Code resolves it from the vault folder:

```
1 suggestion
invoice-api
  local  local/CLAUDE.local.md
         @./sandbox-notes.md resolves from the vault folder and will not load
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Write the content of the imported file into the file itself, or remove the import. Skills
and the other files of a rule are not scanned.

When the project's root exists on this machine, the check also looks at each entry
there. It reports at most one finding for each entry, with the remedy that fits its state.

An entry that git tracks belongs to the project, and `sessionmemory local sync` leaves it
alone:

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/.claude/skills/release-notes
         skills/release-notes is tracked by git; run git rm --cached .claude/skills/release-notes before adopting it
For an AI agent's help, paste the output of: sessionmemory --prompt
```

If the entry is yours, run the command, commit the removal in the project, then run
`sessionmemory local adopt skills/release-notes`. The files stay in the project's earlier
commits. If the project means to share the entry, delete the vault copy instead.

A real file or folder whose content differs from the vault copy is `diverged`:

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/.claude/rules/style.md
         rules/style.md differs from the vault copy; copy the newer one over the vault copy, delete the checkout copy, and run local sync
For an AI agent's help, paste the output of: sessionmemory --prompt
```

An editor that saves by renaming a temporary file over the link leaves this state behind.
Run `sessionmemory local status` to compare both copies. Then copy the newer content over
the vault copy, delete the checkout copy, and run `sessionmemory local sync`.

A link to nothing is reported whether or not git ignores it:

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/.claude/skills/deploy-check
         skills/deploy-check is a dangling symlink; run local sync to replace it
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Run `sessionmemory local sync`, which replaces the link.

The other findings are for a link or a copy that git does not ignore, which shows up as an
untracked file in the project. The remedy depends on what is there:

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/CLAUDE.local.md
         CLAUDE.local.md is not ignored by git; run local sync to add it to info/exclude
For an AI agent's help, paste the output of: sessionmemory --prompt
```

The checkout links to the vault copy. Run `sessionmemory local sync`, which adds the entry
to the file that `git rev-parse --git-path info/exclude` prints.

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/.claude/rules/style.md
         rules/style.md is not ignored by git; run local adopt rules/style.md to replace it with an ignored link
For an AI agent's help, paste the output of: sessionmemory --prompt
```

The checkout holds a real copy with the same content as the vault copy. Run the
`sessionmemory local adopt` command that the finding names, which replaces the copy with a
link and adds the ignore line.

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/.claude/rules/style.md
         rules/style.md is not ignored by git, and a symlink to ~/repos/notes/style.md rather than the vault copy; remove it, then run local sync
For an AI agent's help, paste the output of: sessionmemory --prompt
```

The checkout holds a link to another file. Remove the link, then run
`sessionmemory local sync`.

When `.claude/`, `.claude/skills/`, or `.claude/rules/` is itself a symlink or a file, no
entry under it can be linked, and the finding says so. Replace it with a real folder.

The checkout's `.claude/settings.local.json` is reported when the two copies need your
choice:

```
1 suggestion
invoice-api
  local  ~/repos/invoice-api/.claude/settings.local.json
         settings.local.json differs from the vault copy; run local sync to choose which copy to keep
For an AI agent's help, paste the output of: sessionmemory --prompt
```

Run `sessionmemory local sync` and keep one copy. The same remedy applies when only the
checkout or only the vault has a copy. A settings file that is a symlink is reported
because Claude Code cannot write through it: replace it with a regular file. A settings
file that git tracks is reported with the `git rm --cached` command that keeps it private.
When `.claude/` is a symlink or not a folder, or a copy is a folder or a symlink, the
settings cannot be synced and the finding says so. Replace it with a real folder or a
regular file.

The check covers the project's root on this machine only. `sessionmemory local status` covers each
worktree.

A file in a linked entry, or either copy of `settings.local.json`, can name the home
folder of another machine:

```
1 suggestion
invoice-api
  local  local/CLAUDE.local.md
         CLAUDE.local.md names /Users/sam on line 3, which is not this machine's home folder; write it under ~ or relative to the entry
For an AI agent's help, paste the output of: sessionmemory --prompt
```

A linked entry is one file that every machine reads, so the path works only on the
machine that wrote it. Change the path to start with `~`, or make it relative to the
entry. For `settings.local.json`, edit or remove the rule that holds the path. A file
that cannot be read is reported too, since the check cannot clear it. The check
reports only home folders in the same parent folder as your own, such as `/Users` on
macOS. It does not report `/Users/Shared` or `/home/linuxbrew`.

## Why every finding is a suggestion

Search never surfaces a page that does not match, so an imperfect page costs
nothing but the disk it sits on. Nothing here justifies failing a build, and a check that
failed one would fail it forever.

There is no `--fix`. Each finding above forks on a judgment the command cannot make: a
new filename, where to split a page, what a missing summary says, whether a repository
moved or died. Repair that guessed at any of those would destroy the signal that made the
finding worth reporting. The ticked backlog line is the one with a fixed remedy, and
`/sessionmemory:backlog` applies it, since curating that file is what the skill is for.
