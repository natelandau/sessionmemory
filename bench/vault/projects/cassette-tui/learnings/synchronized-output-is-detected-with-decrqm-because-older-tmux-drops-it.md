---
title: Synchronized output is detected with DECRQM because older tmux drops it
uuid: 44d09f3d-38c2-4ebb-95ba-b91cd20b52cf
summary: ui.sync_output = "auto" asks the terminal with DECRQM whether mode 2026 is supported,
  since older tmux versions swallow the begin and end sequences and the UI flickers.
created: '2026-02-24T13:16:55Z'
updated: '2026-02-24T13:16:55Z'
---
The renderer wraps each frame in the synchronized output sequences
(`CSI ? 2026 h` ... `CSI ? 2026 l`) so the terminal paints the whole frame at once.
Inside older tmux versions the sequences are dropped, and a full redraw (theme change,
resize) flickers.

`[ui] sync_output` takes `"auto"` (default), `"on"`, or `"off"`. With `"auto"`, startup
sends `CSI ? 2026 $ p` (DECRQM) and waits up to 100 ms for the reply. A reply value
of 1 or 2 turns sync on. No reply within 100 ms turns it off and logs
`terminal: no DECRQM reply for mode 2026, synchronized output off`.

The 100 ms wait is why startup is slower over SSH with high latency. Set
`sync_output = "on"` or `"off"` to skip the probe.

## Read when

- the UI flickers in tmux or over SSH
- startup takes 100 ms longer than expected
