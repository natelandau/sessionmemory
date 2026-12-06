---
title: parley.toml rejects unknown keys at boot and names the closest known key
uuid: 9c8f3a83-2809-4a18-86f9-6a037b3709b8
summary: marrowtoml decodes /etc/parley/parley.toml strictly in config/runtime.exs; a typo
  such as socket.heartbeat_ms stops the release before the supervision tree starts, with a
  did-you-mean hint, and PARLEY_CONFIG overrides the path.
created: '2026-01-16T11:23:09Z'
updated: '2026-01-16T11:23:09Z'
---
`config/runtime.exs` loads the file named by `PARLEY_CONFIG`, default
`/etc/parley/parley.toml`, through `Marrowtoml.decode_file!/2` with the schema in
`Parley.Config.Schema`. Any key not in the schema fails boot:

```
** (Parley.Config.Error) parley.toml: unknown key "socket.heartbeat_ms"
   (did you mean "socket.heartbeat_interval_ms"?)
```

Wrong types fail the same way: `parley.toml: socket.max_frame_bytes must be an
integer, got "64k"`. Durations are always integers with a unit suffix in the key
name (`_ms`, `_s`, `_h`), never strings like `"5s"`, so the key says the unit.

Strict decoding was chosen after a silently ignored `socket.max_frame_byte` ran in
staging for two days with the default limit.

Secrets are not in the file. `store.database_url` and the ticket signing key come
from `PARLEY_DATABASE_URL` and `PARLEY_TICKET_KEY`, and the file may not set them;
`parley.toml: store.database_url must come from PARLEY_DATABASE_URL`.

To check a file without starting the app:

```
bin/parley eval "Parley.Config.check!(\"/etc/parley/parley.toml\")"
```

## Read when

- the release fails to boot with Parley.Config.Error
- adding a config key
