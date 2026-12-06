---
title: Enqueueing a duplicate unique_key returns the existing job with Duplicate set, not an error
uuid: a4cb8a49-5c4e-4dba-84e6-177da5d9da3b
summary: Client.Enqueue returns EnqueueResult{ID of the pending job, Duplicate true} when the
  key is taken, and the admin API answers 200 instead of 201, so callers can treat enqueue
  as idempotent.
created: '2026-06-11T10:47:23Z'
updated: '2026-06-11T10:47:23Z'
---
`Client.Enqueue(ctx, relayjobs.EnqueueParams{Kind: "sync_account", UniqueKey:
"acct:991"})` returns `relayjobs.EnqueueResult`. When a pending job with the same
queue and key exists, the result holds that job's `ID` and `Duplicate: true`; the new
payload is discarded, not merged.

The insert is `INSERT ... ON CONFLICT (queue, unique_key) WHERE ... DO NOTHING
RETURNING id`, followed by a `SELECT` for the existing id when no row came back. The
two statements run in one transaction at `READ COMMITTED`, so the select can find
nothing if the existing job finished in between; the client then retries the insert
once.

Over HTTP, `POST /v1/jobs` returns `201 Created` for a new job and `200 OK` with
`"duplicate": true` for an existing one.

An error was considered and rejected: every caller would have wrapped the call in an
"ignore duplicate" check.

## Read when

- handling the result of an enqueue with a unique key
- an enqueue seems to be ignored
