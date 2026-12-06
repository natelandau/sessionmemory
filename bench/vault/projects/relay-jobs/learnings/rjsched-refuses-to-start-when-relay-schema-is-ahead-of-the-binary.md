---
title: rjsched refuses to start when relay_schema is ahead of the binary
uuid: 3ea56b30-fe68-45c6-a40d-9e984b0cdf52
summary: After a rollback to an older build, rjsched exits with "schema version 14 is newer
  than this binary (12)" instead of running against tables it does not understand; roll
  forward or restore, never edit relay_schema.
created: '2026-02-02T09:12:30Z'
updated: '2026-02-02T09:12:30Z'
---
On start, `rjsched` reads the highest version in `relay_schema` and compares it to the
newest migration embedded in the binary. If the database is ahead, it exits with code
3 and:

```
rjsched: schema version 14 is newer than this binary (12); refusing to start
```

This happens after deploying a release with new migrations and then rolling the
deployment back. The old binary would otherwise insert rows that miss new NOT NULL
columns or read states it has no case for.

Migrations are written to be backward compatible for one release where possible, and
such a migration is listed in `migrations/compat.txt`. When every migration above the
binary's version appears there, the binary starts anyway and logs
`schema: running against newer compatible schema 13`.

Never lower the version in `relay_schema` by hand; `ledgerwick` checks file checksums
and the next deploy fails.

## Read when

- a rollback leaves rjsched exiting with code 3
- writing a migration that must tolerate the previous release
