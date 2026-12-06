---
title: SQLite library and playlist store
summary: Keep the library index, playlists, play queue, and resume position in one SQLite
  database with embedded, versioned migrations, and import the old JSON playlists once.
created: '2026-03-30T16:10:00Z'
updated: '2026-11-12T10:20:00Z'
status: shipped
---
# SQLite library and playlist store

This spec replaces the JSON playlist files with one SQLite database that holds the
library index, playlists, the play queue, and the resume state. It defines the schema,
how migrations work, concurrency between the UI and the scanner, and how existing JSON
playlists move over.

## Goals

- Start in under a second with a 50,000-track library, without rescanning every file.
- Store playlists, the queue, and the resume position crash-safely.
- Let the scanner write while the UI reads, without UI freezes.
- Upgrade the schema automatically and refuse to run against a schema the binary does
  not understand.
- Bring every existing JSON playlist into the database without user action.

## Non-goals

- Syncing the database between machines. Users who want this sync the playlists via
  M3U8 export.
- A query language or smart playlists. Planned as a later spec on top of this schema.
- Storing audio data or album art inside the database.
- Supporting more than one running player per database.

## Design

### Location and connection settings

The database is `~/.local/share/cassette/library.db` (`$XDG_DATA_HOME/cassette/` when
that is set). Every connection sets:

| Pragma         | Value     | Why                                                     |
| -------------- | --------- | ------------------------------------------------------- |
| `journal_mode` | `WAL`     | readers do not block the scanner's writes               |
| `synchronous`  | `NORMAL`  | safe against app crashes in WAL; may lose the last commit on power loss |
| `foreign_keys` | `ON`      | playlist items and queue rows reference tracks          |
| `busy_timeout` | `2000`    | covers the longest scanner transaction with margin      |

The original `busy_timeout` of 500 ms was too short while the scanner committed one
track per transaction; with batches of 500 tracks per transaction the longest measured
hold is about 310 ms.

### Schema

```sql
CREATE TABLE artists (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sort_name TEXT);
CREATE TABLE albums (
  id INTEGER PRIMARY KEY, artist_id INTEGER REFERENCES artists(id),
  title TEXT NOT NULL, year INTEGER, art_hash TEXT
);
CREATE TABLE tracks (
  id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE,
  album_id INTEGER REFERENCES albums(id), title TEXT, track_no INTEGER, disc_no INTEGER,
  duration_ms INTEGER, size INTEGER, mtime_ns INTEGER, edge_hash TEXT,
  cue_start INTEGER, cue_end INTEGER
);
CREATE TABLE playlists (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE playlist_items (
  playlist_id INTEGER REFERENCES playlists(id) ON DELETE CASCADE,
  track_id INTEGER REFERENCES tracks(id), position REAL NOT NULL
);
CREATE TABLE queue (position INTEGER PRIMARY KEY, track_id INTEGER REFERENCES tracks(id));
CREATE TABLE resume_state (id INTEGER PRIMARY KEY CHECK (id = 1), track_id INTEGER, position_s INTEGER);
CREATE TABLE schema_meta (version INTEGER PRIMARY KEY, sha256 TEXT NOT NULL, applied_at TEXT NOT NULL);
```

`cue_start`, `cue_end`, and `edge_hash` were added by later migrations; they are shown
here so the schema reads complete.

A track removed from disk is not deleted while a playlist references it; its row gets
`size = NULL` and the UI shows it greyed out. A periodic cleanup deletes such rows
once nothing references them.

### Playlist ordering

`playlist_items.position` is a `REAL`. Inserting between two items uses the midpoint
of their positions; moving an item is a single `UPDATE`. After about 50 inserts in the
same gap the midpoint runs out of `f64` precision, so `insert_between` renumbers the
playlist (positions `1024.0 * n`) in one transaction when the gap is below `1e-9`.
Reads use `ORDER BY position, rowid`.

The queue uses integer positions instead, because it is rewritten as a whole when
shuffled and rarely receives inserts in the middle.

Playlist names are unique ignoring case (`COLLATE NOCASE`), fixing the collision of
`Chill.json` and `chill.json` on case-insensitive filesystems in the JSON design.

### Migrations

Migrations are SQL files in `crates/cassette-store/migrations/`, named
`NNNN_description.sql`, embedded at compile time. A macro rejects gaps in numbering at
compile time. `Store::open`:

1. Reads the highest `schema_meta.version`.
2. If it is higher than the newest migration in the binary, stops with
   `store: library.db has schema 7 but this cassette knows up to 5; upgrade cassette`.
3. Verifies the sha256 of every applied migration against the embedded file, stopping
   with `store: migration NNNN checksum mismatch` on any difference.
4. Applies newer migrations, each in its own transaction, recording version, hash, and
   time.

Before applying any migration to an existing database, the store copies it to
`library.db.bak-v<old version>` using SQLite's online backup API, keeping only the two
most recent backups.

### Single instance

Startup takes an exclusive `flock` on `cassette.pid` next to the database and writes
its pid there. A second player exits with code 3 and
`store: library.db is locked by another cassette (pid N)`. Read-only commands open the
database with `SQLITE_OPEN_READONLY` and do not take the lock.

### Scanner writes

The scanner batches 500 tracks per transaction. A rescan skips files whose `size` and
`mtime_ns` match. On FAT and exFAT volumes, where modification times have 2-second
resolution, it also compares `edge_hash`, an xxh3 of the first and last 64 KiB.

The library view reads in pages of 500 rows and finalizes its statement between pages,
so no read transaction stays open across UI ticks and the WAL can be checkpointed. The
scanner runs `PRAGMA wal_checkpoint(TRUNCATE)` when it finishes.

### Album art

Art is not stored in the database. Each distinct image is written once to
`~/.cache/cassette/art/<first 16 hex digits of sha1>.<ext>`, and `albums.art_hash`
holds the name. Storing art as BLOBs was tried and grew the database to 2.1 GB on the
test library.

### Migration from JSON playlists

On first start with an empty `playlists` table and at least one file in
`~/.local/share/cassette/playlists/*.json`, the store imports every file, as does the
command `cassette migrate-playlists`. Each imported file is renamed to
`<name>.json.migrated`; files that fail to parse are left untouched and reported. A
playlist whose name already exists is imported as `<name> (imported)`.

## Alternatives considered

**Keep JSON for playlists, add SQLite for the library only.** Two storage formats, two
crash-safety stories, and the playlist name collision would remain. Rejected.

**An embedded key-value store.** Fast, but the library view needs sorted and grouped
reads (artist, then album, then track number) that SQL indexes provide for free.

**Integer positions with renumbering on every insert.** Simple, but moving one item to
the top of a 5,000-track playlist rewrites 5,000 rows, which took 40 ms and blocked
the UI. The fractional scheme makes that one row.

**`PRAGMA locking_mode = EXCLUSIVE` for single instance.** Fails on the first write
instead of at start, with an error that does not say another player holds it, and
blocks read-only tools.

## Testing

- Migration tests start from a database at each historical version (fixtures
  generated by `cargo xtask make-db --version N`) and upgrade to the latest, checking
  row counts survive.
- A checksum test edits an embedded migration's text in a test build and asserts the
  mismatch error.
- Property test of playlist ordering against a `Vec` model: random inserts, moves, and
  deletes, 10,000 cases. This test found the precision problem.
- Concurrency test: the scanner inserts 50,000 synthetic tracks while a second thread
  saves the queue every 10 ms; no `SQLITE_BUSY` may surface and no queue save may take
  over 500 ms.
- Single instance: start two players against one temp directory; the second exits 3
  with the expected message.
- JSON import: a directory with valid files, a truncated file, a case-colliding name,
  and missing tracks; check the result and the renamed files.

## Rollout

Shipped on 2026-04-02 with automatic JSON import added on 2026-04-21, after users who
upgraded reported an empty playlist pane. The backup-before-migrate step was added
during review of the first schema change (`0004_cue.sql`) in November, so databases
upgraded before that never got a `.bak-v3` file. Downgrading cassette after a migration
requires restoring that backup by hand: stop cassette, copy
`library.db.bak-v<N>` over `library.db`, and delete `library.db-wal` and
`library.db-shm`, since a WAL from the newer schema replayed onto the older file
corrupts it.
