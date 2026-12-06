---
title: Remote control socket and cassette ctl
created: '2026-08-01T15:00:00Z'
updated: '2026-08-26T19:00:00Z'
status: shipped
---
# Remote control socket and cassette ctl

Let other programs, scripts, and key bindings control a running cassette: play,
pause, skip, query what is playing, and follow events. This spec defines the local
socket, the wire protocol, the `cassette ctl` command, and the MPRIS bridge for Linux
desktops.

## Goals

- Control playback from shell scripts, window manager key bindings, and status bars
  without the terminal window focused.
- A protocol simple enough to use from any language with a socket and a JSON parser,
  including from a shell with standard tools.
- Media keys and desktop widgets work on Linux desktops.
- Only the user who runs cassette can control it.

## Non-goals

- Network control. The socket is local only; there is no TCP listener.
- Authentication beyond file permissions.
- A stable API before 1.0. Commands may change; the protocol carries a version.
- macOS media keys. The system's now-playing integration needs a framework binding
  that was left out.

## Design

### Socket

The player listens on a Unix domain stream socket:

- Linux: `$XDG_RUNTIME_DIR/cassette.sock` (usually `/run/user/<uid>/cassette.sock`).
- macOS, or when `XDG_RUNTIME_DIR` is unset: `/tmp/cassette-<uid>.sock`.
- Override: `[ctl] socket = "/path/to.sock"`.

The socket is created with mode 0600. `$TMPDIR` on macOS was rejected because its long
per-user path plus the file name came close to the 104-byte `sun_path` limit.

Startup with an existing socket file connects to it first. If the connect succeeds,
another player owns it and startup exits with
`ctl: another cassette is listening on <path>`. If it fails with `ECONNREFUSED`, the
file is stale from a crash: it is unlinked and bound. Unlinking without this check
allowed a second player to take the socket from a running one.

`[ctl] enabled = false` disables the socket entirely.

### Protocol

Newline-delimited JSON, UTF-8. Every request is an object:

```json
{"id": 1, "cmd": "volume", "args": {"percent": 40}}
```

Every reply echoes the id:

```json
{"id": 1, "ok": true, "result": {"percent": 40}}
{"id": 2, "ok": false, "error": "unknown command: skip"}
```

Rules:

- `id` is required, any JSON number or string. Missing: `{"id": null, "ok": false,
  "error": "missing id"}`.
- Lines are at most 65536 bytes. A longer line gets `line too long` and the server
  closes the connection.
- The first request on a connection may be `{"id": 0, "cmd": "hello"}`; the reply
  carries `{"protocol": 1, "version": "0.9.0"}`. Clients should check `protocol`.
- Requests are handled in order per connection. Up to 16 connections at once; the
  17th is accepted and closed with `{"id": null, "ok": false, "error": "too many
  connections"}`.

### Commands

| Command       | Args                          | Result                         |
| ------------- | ----------------------------- | ------------------------------ |
| `hello`       |                               | protocol and version           |
| `play`        | optional `path`               | starts playback or plays path  |
| `pause`, `toggle`, `stop` |                   | new state                      |
| `next`, `prev`|                               | new track                      |
| `seek`        | `seconds`, or `relative`      | new position                   |
| `volume`      | `percent` 0..100              | new volume                     |
| `queue.add`   | `paths` (array)               | count added                    |
| `queue.clear` |                               |                                |
| `now`         |                               | track, position, state, art path, gapless state |
| `subscribe`   | optional `events` (array)     | then pushes events             |
| `quit`        |                               | flushes state and exits        |

After `subscribe`, the server pushes event objects without an id:
`{"event": "track", "track": {...}}`, `{"event": "state", "state": "paused"}`,
`{"event": "position", "seconds": 91}` (once a second while playing, only when
subscribed to `position` explicitly).

### cassette ctl

`cassette ctl <cmd> [args]` sends one request, prints the result, and exits 0 on
`ok`, 1 on an error reply, and 2 when no player is listening
(`ctl: no cassette running (no socket at <path>)`).

Output is human-readable by default (`now` prints `artist - title [01:23/04:56]`) and
the raw result with `--json`. `cassette ctl subscribe` prints one line per event until
interrupted, which makes status bar integration a single pipe.

`cassette ctl queue add` with more than 1000 paths splits them into several requests so
no line exceeds the limit.

### MPRIS bridge

On Linux with the `mpris` cargo feature (on by default in release builds), cassette
registers `org.mpris.MediaPlayer2.cassette` on the session bus and implements the
`Player` interface on top of the same internal commands the socket uses. MPRIS counts
time in microseconds; the bridge converts from the player's milliseconds at the
boundary only. Without a session bus, it logs
`mpris: no session bus, media keys disabled` once.

`CanGoNext`, `CanGoPrevious`, and `CanSeek` are updated on every queue change, since
some desktop widgets grey out buttons based on them and never ask again.

## Alternatives considered

**An HTTP server on localhost.** Easier for browsers and some tools, but any local user
(and any web page, through DNS rebinding) could reach it. A Unix socket with mode 0600
restricts it to the user.

**Named pipes (FIFO) for commands.** No replies, no events, and a writer blocks if the
player is not running.

**A binary protocol.** Smaller, but unusable from shell scripts. JSON lines can be
driven with `printf ... | nc -U` in a pinch.

**MPRIS only.** Linux-only and heavy for scripts. The socket is the primary interface,
MPRIS a bridge.

## Security

The socket's mode is 0600 and its directory (`XDG_RUNTIME_DIR`) is 0700 by
specification. On macOS, `/tmp` is world-writable, so the socket name is predictable;
the player refuses to start if a file at the path exists and is owned by another user,
with `ctl: <path> is owned by uid N, refusing to use it`. `queue.add` and `play`
accept any path the user can read, which grants nothing a user of the same account
does not already have.

## Testing

- Protocol tests over a socket pair: each command, a missing id, an unknown command,
  a 65537-byte line, 17 concurrent connections.
- Stale socket test: create the socket file without a listener, start the player,
  assert it binds. Live socket test: start two players, assert the second exits with
  the expected message and the first still answers.
- Ownership test on macOS CI: a socket file owned by another uid, created with a
  test helper running as `nobody`; the player refuses it.
- `cassette ctl` exit codes 0, 1, and 2.
- MPRIS: a test on the Linux runner with a private `dbus-daemon --session` checks the
  bus name, `Position` in microseconds after a seek to 90 s (90,000,000), and the
  `Can*` properties after emptying the queue.

## Rollout

The socket and `ctl` shipped on 2026-08-05, MPRIS on 2026-08-26. The `hello` command
and protocol version were added before the first release that included the socket, so
there is no protocol 0. The `quit` command was added after a report that a window
manager key binding could not stop cassette cleanly: `pkill` lost up to one second of
queue position, while `quit` flushes before exiting.

## Examples

A window manager key binding for play and pause:

```
bindsym XF86AudioPlay exec cassette ctl toggle
```

A status bar module that shows the current track and updates on change, without
polling:

```bash
cassette ctl subscribe --json | while read -r line; do
  printf '%s\n' "$line" | jq -r 'select(.event == "track") | "\(.track.artist) - \(.track.title)"'
done
```

When no player is running, `subscribe` exits 2 at once. Status bars that restart their
module in a loop should sleep between attempts; a loop without a sleep spawned
hundreds of processes a second in one reported setup.

To drive a player that uses a non-default socket, pass `cassette ctl --socket <path>`
or set `CASSETTE_SOCKET`; the flag wins over the variable, and both win over the
config file, since `ctl` reads `[ctl] socket` from the same `cassette.toml` as the
player.
