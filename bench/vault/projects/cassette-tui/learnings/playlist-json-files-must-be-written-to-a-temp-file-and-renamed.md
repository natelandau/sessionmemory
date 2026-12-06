---
title: Playlist JSON files must be written to a temp file and renamed
uuid: d01e13be-235f-461f-8392-3dd14744f3e0
summary: 'A crash during a playlist save left a truncated JSON file that failed to load with
  "playlist: EOF while parsing", so saves now write playlist.json.tmp and rename it.'
created: '2026-02-10T15:02:42Z'
updated: '2026-02-10T15:02:42Z'
---
Before the SQLite store, each playlist was a JSON file under
`~/.local/share/cassette/playlists/<name>.json`. `PlaylistFile::save` opened the file
with `File::create` and streamed into it. A crash or a `kill -9` mid-write left a
truncated file, and the next start refused it:

```
playlist: EOF while parsing a list at line 1 column 8192 in rainy-day.json
```

Saves now write `<name>.json.tmp` in the same directory, `fsync` it, and rename it
over the original. Rename is atomic on the same filesystem, so a reader sees either
the old file or the new one. A leftover `.tmp` from a crash is deleted at startup.

This applied to the JSON era only. The SQLite store replaced these files in April.

## Read when

- reading old playlist code or an old bug report about lost playlists
- writing any user file that must survive a crash
