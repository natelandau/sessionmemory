---
title: Retry delay is base_delay times 2 to the attempt, with full jitter, capped at 30 minutes
uuid: b5471177-160c-4ee3-888d-ae67d3217309
summary: After a failed attempt n, run_at moves forward by a random duration between 0 and
  min(retry.max_delay, retry.base_delay * 2^(n-1)); defaults are 2s and 30m.
created: '2026-04-16T16:27:35Z'
updated: '2026-04-16T16:27:35Z'
---
`internal/backoff.Delay(attempt, policy)` computes:

```
ceiling = min(max_delay, base_delay * 2^(attempt-1))
delay   = random in [0, ceiling)        # jitter = "full"
```

With `retry.base_delay = "2s"` and `retry.max_delay = "30m"`, the ceilings are 2s,
4s, 8s, ... and reach 30m at attempt 11. With the default `max_attempts = 8` a job
gives up after a worst-case total of about 8.5 minutes of waiting.

Full jitter replaced "equal jitter" (half fixed, half random) after a downstream API
outage: 3,000 jobs failed in the same second and equal jitter brought them back in a
tight band, failing again together. Full jitter spreads them across the whole window.

`retry.jitter = "none"` exists for tests only and logs a warning at start. A job kind
can override the policy through `relayjobs.WorkerOptions{Retry: ...}`.

The exponent is clamped at 30 to avoid overflowing `time.Duration`.

## Read when

- a job retries sooner or later than expected
- choosing retry settings for a new job kind
