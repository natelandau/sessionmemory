---
title: Job dependencies
summary: Let a job name its parent jobs at enqueue time and stay waiting until every parent
  succeeds, with the edges stored in a relay_job_edges table.
created: '2026-12-01T10:00:00Z'
updated: '2026-12-03T16:00:00Z'
status: draft
---
# Job dependencies

Let a job wait until one or more other jobs have succeeded, so multi-step work such as
"export, then compress, then upload" is declared at enqueue time instead of each
handler enqueueing the next step.

## Goals

- Enqueue a job with a list of parent job ids; it becomes claimable only after every
  parent succeeds.
- The waiting job is visible in the admin API with the parents it waits on.
- A failed chain leaves a clear record of which step failed and what did not run.

## Non-goals

- A workflow language, conditional branches, or passing outputs between jobs.
  Handlers pass data through their own storage, as now.
- Dependencies across queues on different databases.
- Cycles. Parents must already exist when the child is enqueued, so a cycle cannot be
  formed.

## Design (proposed)

New enum value `waiting`, added alone in a `-- ledgerwick:no-transaction` migration.

```sql
CREATE TABLE relay_job_edges (
  parent_id bigint NOT NULL REFERENCES relay_jobs (id) ON DELETE CASCADE,
  child_id  bigint NOT NULL REFERENCES relay_jobs (id) ON DELETE CASCADE,
  PRIMARY KEY (parent_id, child_id)
);
ALTER TABLE relay_jobs ADD COLUMN pending_parents int NOT NULL DEFAULT 0;
```

`EnqueueParams.After []int64` (at most 50 parents). The child is inserted as
`waiting` with `pending_parents` equal to the number of parents not yet `succeeded`;
if that is 0 it is inserted `available` directly.

When parents succeed, the completer's batched update also runs, in the same
transaction:

```sql
UPDATE relay_jobs c SET pending_parents = pending_parents - x.n,
  state = CASE WHEN pending_parents - x.n = 0 THEN 'available' ELSE state END
FROM (SELECT child_id, count(*) n FROM relay_job_edges
      WHERE parent_id = ANY($1) GROUP BY child_id) x
WHERE c.id = x.child_id AND c.state = 'waiting';
```

It must be one transaction with the completion: otherwise a crash between the two
would leave a child waiting on a parent that already succeeded.

Retention must not delete a succeeded parent while a child still waits on it; the
pruner skips rows that appear as `parent_id` of a `waiting` child.

## Open questions

1. A parent that goes `dead` or `cancelled`: leaning toward moving every waiting
   descendant to `cancelled` with error `parent 4821 is dead`, rather than leaving
   them `waiting` indefinitely. Retrying the dead parent through the admin API would
   then need to revive its descendants too.
2. Should `waiting` jobs count in `relay_queue_depth`? Probably as their own state.
3. The alternative of children polling parents through `Snooze` needs no schema
   change but costs a claim every few seconds per waiting job and runs into
   `retry.max_snoozes`. Recorded as rejected unless the schema change is blocked.

## Testing (planned)

- Diamond: D after B and C, both after A. D runs once, after both.
- Crash between parent completion and child release, simulated by failing the
  transaction: the child must not be released without the parent's success.
- Pruning skips a parent with a waiting child.
