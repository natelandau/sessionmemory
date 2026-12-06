---
title: Webhooks older than 300 seconds are rejected with stale_signature
uuid: c17bb954-828c-477d-9ed6-4b7b27c7f975
summary: The webhook handler refuses an event whose signed timestamp t is more than
  psp.webhook_tolerance_seconds (300) from the server clock, returning 400 stale_signature, which
  blocks replay of a captured request; the provider then retries with a fresh timestamp.
created: '2026-02-26T17:30:12Z'
updated: '2026-02-26T17:30:12Z'
---
The `t=` value in `Psp-Signature` is part of the signed message, so it cannot be
changed without the secret. The handler compares it to `Date.now()`:

```
if (Math.abs(nowSeconds - t) > config.psp.webhook_tolerance_seconds) -> 400 stale_signature
```

The default is 300 seconds. A valid but old request captured from a log or a proxy
can therefore be replayed for at most five minutes, and the event-id dedupe catches
those.

Two traps:

- The check is against the instance clock. A container whose clock drifted 6 minutes
  rejected every webhook while the other instances accepted them, so the failures
  looked random. Instances run with NTP and the health check reports clock offset
  over 30 seconds as degraded.
- Replaying an event from the provider's dashboard sends a new timestamp and
  signature, so manual replays are never stale. Re-posting a saved request body with
  `curl` always is.

The order of checks is signature first, then age, so a forged request gets
`bad_signature` and never learns anything about the timestamp rule.

## Read when

- some webhooks fail with stale_signature
- replaying a payment event by hand
