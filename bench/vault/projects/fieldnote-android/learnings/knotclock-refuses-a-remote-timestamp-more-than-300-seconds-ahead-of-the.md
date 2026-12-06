---
title: knotclock refuses a remote timestamp more than 300 seconds ahead of the local clock
uuid: 8dc31ffc-3909-4d68-9165-43fb2f48a866
summary: sync.max_clock_skew_s (default 300) bounds how far observe() lets a remote
  timestamp drag the local clock forward; a larger jump fails the pull with
  KnotclockSkewException and the app asks the surveyor to fix the phone's time.
created: '2026-04-09T16:51:19Z'
updated: '2026-04-09T16:51:19Z'
---
A hybrid logical clock trusts the largest timestamp it has seen. Without a bound, one
phone with its clock set a year ahead would push every other device's clock a year
ahead too, and its edits would win every conflict until then.

`knotclock.observe(remote)` checks `remote.physical - System.currentTimeMillis()`.
Above `sync.max_clock_skew_s` (default `300`) it throws:

```
KnotclockSkewException: remote timestamp 2026-04-09T17:12:04.311Z is ahead of local clock by 412s (limit 300s)
```

The pull stops before writing anything. The server applies the same check on push
and answers `409 {"error": "clock_skew", "offset_s": 412}`.

Either way the app shows a blocking banner: "Your phone's clock is off by 7 minutes.
Turn on automatic date and time in Settings, then sync again." Capture keeps working;
edits made meanwhile carry the local clock and are pushed once the time is fixed.

Setting the key to `0` disables the check. Do not; it was only meant for the fake
server's clock tests.

## Read when

- a device cannot sync and shows a clock warning
- seeing KnotclockSkewException or 409 clock_skew
