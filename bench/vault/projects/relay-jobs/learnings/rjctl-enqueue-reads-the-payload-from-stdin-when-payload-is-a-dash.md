---
title: rjctl enqueue reads the payload from stdin when --payload is a dash
uuid: b0af6707-2fe7-4ce3-9001-d9d838006fbd
summary: rjctl enqueue --kind send_digest --payload - takes JSON on stdin; quoting large JSON
  on the command line broke in shells, and --payload @file.json reads a file.
created: '2026-05-20T14:03:38Z'
updated: '2026-05-20T14:03:38Z'
---
`rjctl enqueue` accepts the payload three ways:

- `--payload '{"user_id": 42}'` inline,
- `--payload @digest.json` from a file,
- `--payload -` from stdin, for piping from `jq` or another script.

The payload must be a JSON object; an array or scalar fails with
`rjctl: payload must be a JSON object, got array`.

Other flags: `--queue` (default `default`), `--run-at` in RFC 3339 or a relative
`+15m`, `--priority` (0 to 4, lower runs first, default 2), `--unique-key`, and
`--max-attempts`. `--dry-run` prints the row it would insert.

`rjctl` talks to the admin API, not to Postgres, and reads its address and token
from `RJCTL_ADDR` and `RJCTL_TOKEN_FILE`, falling back to `~/.config/rjctl/config.toml`.

## Read when

- enqueueing a job by hand
- scripting rjctl
