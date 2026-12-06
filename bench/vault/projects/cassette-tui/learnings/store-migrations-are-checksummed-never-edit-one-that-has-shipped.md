---
title: Store migrations are checksummed; never edit one that has shipped
uuid: 93d544be-eeee-4355-af02-14835508e050
summary: cassette-store embeds migrations/NNNN_name.sql and records each file's checksum in
  schema_meta, so editing a released migration fails startup with "migration 0003 checksum
  mismatch".
created: '2026-04-02T12:27:42Z'
updated: '2026-04-02T12:27:42Z'
---
Migrations live in `crates/cassette-store/migrations/` as `0001_init.sql`,
`0002_playlists.sql`, and so on, embedded with `include_str!`. On open, the store
applies every migration above `schema_meta.version` in one transaction each and
records the file's sha256 next to its number.

At every open it also re-hashes the already applied migrations. If a shipped file was
edited, startup stops with:

```
store: migration 0003 checksum mismatch (database has 9f2c..., binary has 41ab...)
```

Fix a released migration by adding a new one. During development, before a
migration has been in any release, delete the local `library.db` instead of editing
and hoping.

## Read when

- adding or changing a SQL migration
- a developer build refuses to open library.db
