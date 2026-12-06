---
title: Playlists as JSON files
summary: Store each saved playlist as one JSON file in the data directory, readable and editable
  in any text editor, with no database.
created: '2026-02-02T14:30:00Z'
updated: '2026-03-30T16:10:00Z'
status: superseded
superseded_by: 2026-03-30-sqlite-library-and-playlist-store.md
---
# Playlists as JSON files

Store each saved playlist as one human-readable JSON file so users can edit, back up,
and share playlists without any tool, and so cassette needs no database yet.

## Goals

- Save, load, rename, and delete named playlists.
- One file per playlist, readable and editable in any text editor.
- No new dependency beyond the JSON serializer already in the workspace.

## Non-goals

- A library database. The library view keeps scanning folders at start.
- Smart playlists defined by queries.
- Sync between machines.

## Design

Playlists live in `~/.local/share/cassette/playlists/<name>.json`, where `<name>` is
the playlist name with `/` replaced by `_`. The format:

```json
{
  "name": "rainy day",
  "version": 1,
  "tracks": [
    {"path": "/music/Artist/Album/01 Song.flac", "added": "2026-02-02T14:30:00Z"}
  ]
}
```

Paths are absolute. A track whose file is missing is kept and shown greyed out.
`PlaylistFile::save` serializes and writes the whole file on every change, which is
fine at the expected sizes (a 2,000-track playlist is about 200 KB).

Import and export of M3U8 use the same structures: `cassette playlist import
foo.m3u8` creates `foo.json`; `cassette playlist export <name>` writes M3U8 to stdout.

## Testing

Round-trip tests for the JSON format, M3U8 import of relative and absolute paths, and
a rename test that checks the old file is gone.

## Outcome

Superseded by the SQLite library and playlist store. Two problems decided it: saves
were not crash-safe until a temp-file rename was added, and names differing only in
case collided on case-insensitive filesystems. The store also needed a database for
the library itself, and keeping playlists in a second format beside it had no benefit.
