---
title: Retry and backoff policy
summary: Retry failed jobs with exponential backoff and full jitter up to max_attempts, then
  mark them dead, and let a handler stop retries or ask for a later attempt.
created: '2026-04-14T09:00:00Z'
updated: '2026-04-22T15:00:00Z'
status: shipped
---
# Retry and backoff policy

Decide when a failed job runs again, how long it waits, when it gives up, and how a
handler can say "never retry" or "not yet". Replaces the fixed 10 second retry delay
that shipped with the queue.

## Goals

- Failed jobs retry with growing delays so a struggling dependency gets room to
  recover.
- Many jobs that fail at the same moment do not retry at the same moment.
- A handler can end retries for an error that retrying cannot fix.
- A handler can postpone a job without it counting as a failure.
- Every attempt's error is kept on the job for the admin API.
- Defaults that suit most job kinds, with per-kind overrides.

## Non-goals

- Circuit breaking per downstream service. Retries are per job; a queue-wide pause is
  a separate concern (see the rate limits draft).
- Retrying inside one attempt. Handlers decide their own in-attempt retries.
- Moving dead jobs to another table. `dead` is a state in `relay_jobs`.

## Background

With a fixed 10 second delay, a downstream outage in March made 3,000 webhook jobs
fail in the same second, retry together 10 seconds later, fail together again, and
reach `max_attempts` in under 90 seconds, long before the outage ended. All 3,000
needed manual retries.

## Design

### Attempts

`attempt` is incremented at claim time. A job with `attempt >= max_attempts` that
fails goes to `dead`. Default `retry.max_attempts = 8`; a job may set its own at
enqueue (`EnqueueParams.MaxAttempts`, 1 to 100).

### Delay

`internal/backoff.Delay(attempt, policy)`:

```
ceiling = min(max_delay, base_delay * 2^(attempt-1))
delay   = uniform random in [0, ceiling)
```

Defaults `retry.base_delay = "2s"`, `retry.max_delay = "30m"`. Ceilings by attempt:
2s, 4s, 8s, 16s, 32s, 64s, 128s, 256s; the cap of 30m is reached at attempt 11.
Worst-case total wait over 8 attempts is about 8.5 minutes; the expected total is
half that.

The exponent is clamped at 30 so the multiplication cannot overflow
`time.Duration`.

The failed attempt writes `state = 'available'` and `run_at = now() + $delay::interval`
directly, without going through `scheduled`. The claim query's `run_at <= now()`
filter keeps the job invisible until then. Going through `scheduled` would add up to
one scheduler tick to every retry.

### Jitter

`retry.jitter` is `"full"` (default) or `"none"`. Equal jitter (half the ceiling fixed,
half random) was implemented first and replayed against the recorded March failure
times: retries returned in bands 1 to 2 seconds wide and failed together again. Full
jitter spread each attempt over its whole window. `"none"` exists for tests and logs
`retry: jitter disabled, retries will synchronize` at start.

### Error history

Each failure appends to `errors`:

```json
{"attempt": 3, "at": "2026-04-16T14:02:11Z", "error": "post https://...: 503",
 "permanent": false}
```

The array keeps the last 20 entries; older ones are dropped, oldest first, so a
long-lived snoozing job cannot grow the row without bound. Each error string is
truncated to 2,000 bytes.

### Permanent errors

`relayjobs.Permanent(err)` wraps an error so the worker sends the job to `dead` at
once with `"permanent": true` in its error entry. Detection is
`errors.As(err, &relayjobs.PermanentError{})`, which follows `%w` wrapping. Wrapping
with `%v` or `%s` turns the error into a string and loses the marker; a billing
handler that did this retried invalid cards 8 times each. The `relayvet` analyzer
(`tools/relayvet`, run by `make lint`) flags `%v` and `%s` applied to an `error` in
`fmt.Errorf` inside any function passed to `relayjobs.Handle`.

### Snooze

`relayjobs.Snooze(d)` returned from a handler means "run again later, this was not a
failure". The worker:

- sets `state = 'available'`, `run_at = now() + d` (d raised to at least 1s);
- decrements `attempt` back to its pre-claim value;
- increments `snoozes`; appends nothing to `errors`.

`retry.max_snoozes` (default 50) bounds a job that snoozes forever. The next snooze
past the limit dead-letters the job with `snoozed 51 times, limit is 50`. Migration
0011 adds the `snoozes int NOT NULL DEFAULT 0` column.

### Panics

A handler panic is recovered, logged with its stack at ERROR, and treated as an
ordinary failure with error text `panic: <value>`. It is retried like any other
failure. A panic is not made permanent, because most panics observed were nil
dereferences on unexpected data that a fix and a manual retry should be able to
recover.

### Timeouts

`relayjobs.WorkerOptions{Timeout: ...}` per kind; default `workers.job_timeout =
"10m"`. On expiry the handler's context is cancelled with cause
`relayjobs.ErrJobTimeout`. If the handler returns within 5 seconds, the result is a
normal failure with text `job timed out after 10m0s`. If it does not, the job's lease
lapses and the reaper retries it.

### Per-kind overrides

```go
relayjobs.Handle(w, "send_webhook", sendWebhook, relayjobs.WorkerOptions{
    Retry: &relayjobs.RetryPolicy{MaxAttempts: 12, BaseDelay: 5 * time.Second,
        MaxDelay: time.Hour},
    Timeout: 30 * time.Second,
})
```

Unset fields fall back to the `[retry]` section of `rjsched.toml`.

### Configuration

```toml
[retry]
max_attempts = 8
base_delay = "2s"
max_delay = "30m"
jitter = "full"
max_snoozes = 50

[workers]
job_timeout = "10m"
```

### Metrics

- `relay_jobs_failed_total{queue, kind}`: failed attempts that will retry.
- `relay_jobs_dead_total{queue, kind, reason}`: `reason` is `max_attempts`,
  `permanent`, `max_snoozes`, or `lease_expired`.
- `relay_jobs_snoozed_total{queue, kind}`.

## Alternatives considered

- **Decorrelated jitter** (`delay = random(base, prev * 3)`): similar spread, but the
  delay depends on the previous delay, which would need another column. Full jitter
  needs only the attempt number.
- **A fixed retry schedule table** (`[1s, 5s, 30s, 5m, ...]`): easy to read, but every
  kind with different needs would carry its own table.
- **Refunding the attempt on timeout**: rejected; a job that always times out would
  loop forever, the same reasoning as lease expiry.

## Error handling

- The failure write itself fails (database unreachable when recording the error):
  the worker retries the write 3 times over 1 second, then gives up and logs
  `retry: could not record failure of job 4821: <error>`. The job keeps its lease,
  which expires, and the reaper requeues it with a "lease expired" entry. The original
  handler error is lost from `errors` but kept in the worker's log.
- A `Snooze` with a duration above `retry.max_delay` is clamped to `max_delay`, so a
  bug cannot park a job for a year.
- `Permanent(nil)` returns nil, so `return relayjobs.Permanent(err)` on a nil `err`
  counts as success, matching how `fmt.Errorf("%w", nil)` behaves in a wrap chain.

## Operational notes

- Retrying many dead jobs after an outage: `rjctl jobs list --state dead --queue
  webhooks --all --format ids | rjctl jobs retry -` retries every dead job on a queue.
  Retried jobs get `attempt = 0` and a fresh backoff series.
- Reading `errors`: the last entry is the most recent attempt. A job with eight
  identical entries usually has a deterministic bug and is a candidate for
  `Permanent`; a job with mixed timeouts and 503s is a dependency problem.
- `relay_jobs_dead_total{reason="max_attempts"}` rising for one kind is the main
  signal to check that kind's retry override. The alert `RelayDeadJobsRising` fires
  above 50 dead jobs per hour in total.

## Testing

- `Delay` tests: ceilings for attempts 1 to 40 with jitter `"none"`, the clamp at
  exponent 30, and a 10,000-sample check that full jitter stays within `[0, ceiling)`
  with a mean near half the ceiling (within 3%).
- Replay test: the 3,000 recorded failure timestamps from March, fed through the
  policy, must produce no one-second window holding more than 120 retries of the same
  attempt. Equal jitter produced 1,100 in its worst second; full jitter produced 71.
- Handler tests for `Permanent` wrapped with `%w` at three levels, `Snooze` at the
  limit, and a panic.
- `relayvet` has its own analysistest fixtures with 14 positive and 9 negative cases.

## Rollout

Shipped 2026-04-22 in v0.7.0. Jobs already waiting under the fixed delay kept their
`run_at`; only new failures use the new policy. Migration 0011 adds `snoozes`. The
`relayvet` analyzer found 12 `%v` wraps across two services in its first run, all
fixed before the release.
