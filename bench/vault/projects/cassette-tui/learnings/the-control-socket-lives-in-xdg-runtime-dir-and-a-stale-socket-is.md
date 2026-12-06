---
title: The control socket lives in XDG_RUNTIME_DIR, and a stale socket is unlinked only after
  a failed connect
uuid: 40797c0d-b39b-44e9-b624-06a0162ef271
summary: cassette listens on $XDG_RUNTIME_DIR/cassette.sock (or /tmp/cassette-$UID.sock on
  macOS); a crash leaves the file behind, so startup tries to connect first and unlinks it
  only when nothing answers.
created: '2026-08-05T15:54:32Z'
updated: '2026-08-05T15:54:32Z'
---
`cassette ctl` talks to the running player over a Unix domain socket. The path is
`$XDG_RUNTIME_DIR/cassette.sock`. macOS has no `XDG_RUNTIME_DIR`, so there it is
`/tmp/cassette-$UID.sock`, created with mode 0600.

After a crash the socket file remains and `bind` fails with `Address in use`. Startup
now connects to the existing path first:

- Connect succeeds: another player is running; exit with
  `ctl: another cassette is listening on /run/user/1000/cassette.sock`.
- Connect fails with `ECONNREFUSED`: the file is stale; unlink it and bind.

Unlinking without the connect check let a second player steal the socket from the
first, which then never received commands.

## Read when

- `cassette ctl` reaches the wrong instance or none
- changing socket setup
