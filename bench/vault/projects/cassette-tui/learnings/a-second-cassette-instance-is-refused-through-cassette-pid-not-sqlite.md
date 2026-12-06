---
title: A second cassette instance is refused through cassette.pid, not SQLite locking
uuid: 5372f53f-f952-4fef-8839-5aad5fac0dba
summary: 'Two players sharing library.db fought over WAL checkpoints, so startup takes an
  exclusive lock on cassette.pid and exits with "store: library.db is locked by another cassette
  (pid N)".'
created: '2026-04-02T12:26:28Z'
updated: '2026-04-02T12:26:28Z'
---
`library.db` lives in `~/.local/share/cassette/` and runs in WAL mode with
`busy_timeout = 2000`. SQLite allows two processes on it, but two cassette players
both rewrote the queue table on every track change and the loser hit `SQLITE_BUSY`
after the 2 s timeout, freezing its UI.

Startup now takes an exclusive advisory lock on `~/.local/share/cassette/cassette.pid`
and writes its pid there. If the lock is held it exits with code 3 and:

```
store: library.db is locked by another cassette (pid 4121)
```

`cassette ctl` commands do not take the lock; they talk to the running player over
its socket. Read-only tools such as `cassette scan --dry-run` open the database with
`SQLITE_OPEN_READONLY` and skip the lock too.

## Read when

- seeing "locked by another cassette" after a crash (the lock is released by the OS,
  so a stale pid file alone never blocks)
- adding a subcommand that writes to library.db
