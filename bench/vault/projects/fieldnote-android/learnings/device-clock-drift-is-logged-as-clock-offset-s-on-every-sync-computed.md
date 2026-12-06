---
title: Device clock drift is logged as clock_offset_s on every sync, computed from the server's Date header
uuid: 5926a843-519f-408c-a84b-101bf7ca510b
summary: The sync log line records the difference between the device clock and the server's
  Date header, halved round trip included, so a phone with a wrong clock is visible in the
  exported diagnostics before it causes a conflict.
created: '2026-03-19T15:30:44Z'
updated: '2026-03-19T15:30:44Z'
---
Every sync request records the device time before sending and after receiving, and
reads the response's `Date` header. `SyncDiagnostics` stores

```
clock_offset_s = server_date - (sent_at + round_trip / 2)
```

rounded to whole seconds, and logs it with each sync:

```
sync: pushed 12 pulled 3 clock_offset_s=-31536114 rtt_ms=840
```

That example is a phone that believed it was a year earlier than it was.

The value is in Settings > About > Export diagnostics (a zip with the last 2,000 sync
log lines), and the survey server stores the last reported offset per device, so
support can list devices off by more than five minutes.

The `Date` header has one-second resolution, so offsets under about two seconds are
noise. Nothing in the app corrects the clock or adjusts timestamps with this value; it
is diagnostic only.

## Read when

- suspecting a device clock in a sync problem
- reading exported diagnostics
