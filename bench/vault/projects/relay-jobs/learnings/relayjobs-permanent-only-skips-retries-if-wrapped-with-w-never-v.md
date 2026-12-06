---
title: relayjobs.Permanent only skips retries if wrapped with %w, never %v
uuid: 2ba1b81b-f4ce-49d2-a08b-01718a3311ed
summary: A handler error wrapped with fmt.Errorf("...%v", err) hides the Permanent marker from
  errors.As, so the job retried eight times instead of going straight to dead.
created: '2026-04-20T11:45:02Z'
updated: '2026-04-20T11:45:02Z'
---
A handler returns `relayjobs.Permanent(err)` when retrying cannot help (invalid
payload, a 404 from the target). The worker checks with
`errors.As(err, &relayjobs.PermanentError{})` and moves the job to `dead` at once,
with `errors[-1].permanent = true`.

The check follows the wrap chain, so the marker survives
`fmt.Errorf("charge %d: %w", id, err)`. It does not survive `%v` or `%s`, which turn
the error into a plain string. A billing handler used `%v` and every invalid card
retried 8 times over about 8 minutes, calling the payment provider each time.

The `relayvet` analyzer in `tools/relayvet` now flags `fmt.Errorf` with `%v` applied
to an error in any function registered as a handler. It runs in `make lint`.

The same applies to `relayjobs.Snooze`, which is also detected with `errors.As`.

## Read when

- a job that should fail permanently keeps retrying
- writing error handling in a job handler
