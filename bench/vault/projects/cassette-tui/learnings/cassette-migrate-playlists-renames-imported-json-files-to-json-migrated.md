---
title: cassette migrate-playlists renames imported JSON files to .json.migrated
uuid: c24d025b-749f-4882-8e29-d80fb9f16842
summary: The one-time import of JSON playlists into library.db keeps each source file renamed
  to <name>.json.migrated, which is also how a rerun knows to skip it.
created: '2026-04-21T16:40:13Z'
updated: '2026-04-21T16:40:13Z'
---
`cassette migrate-playlists` reads every `~/.local/share/cassette/playlists/*.json`,
inserts each playlist into the SQLite store, and renames the source to
`<name>.json.migrated`. It never deletes them, so a user can roll back to an older
release by renaming the files back.

A rerun only looks at `*.json`, so already migrated files are skipped without
checking the database. A playlist whose name already exists in the store is imported
as `<name> (imported)` rather than merged.

Tracks whose paths no longer exist are still imported and shown greyed out; the
command prints `migrate: 12 of 340 tracks not found on disk` per playlist.

Startup runs the migration automatically once when the store is empty and the JSON
directory has files. The command exists for people who restored old files later.

## Read when

- a user reports missing playlists after upgrading past the JSON era
- touching playlist import code
