---
title: Incremental loads with run-start watermarks
summary: Pull only changed orders and returns each night by asking the partner API for rows
  updated since the start time of the last successful run.
created: '2026-02-09T10:00:00Z'
updated: '2026-03-02T09:00:00Z'
status: superseded
superseded_by: 2026-03-02-incremental-loads-with-source-watermarks-and-overlap.md
---
# Incremental loads with run-start watermarks

Pull only changed orders and returns from the partner API each night, instead of the
full export the partner sends weekly. Record, per source, the time the last successful
run started, and ask the API for rows updated since then.

## Goals

- Nightly orders pull in under 10 minutes at current volume (about 2,500 changed orders
  per night, against 1.4 million in a full export).
- No row missed between two runs.
- A failed run leaves the watermark unchanged, so the next run covers its range.

## Non-goals

- Deletes. The partner never deletes orders; cancellations are a status.
- Sub-daily freshness.

## Design

Table `sluice_meta.watermarks (source, value timestamptz, run_id, updated_at)`.

- At run start, the ingest stage reads `value` and requests
  `GET /v3/orders?updated_since=<value>`.
- It records `run_started_at`, the runner's clock when the run began.
- After the load stage succeeds, `value` is set to `run_started_at`.

Using the run start rather than the end means rows changed during the run are pulled
again next night, which the upsert absorbs.

The first run of a source has no watermark and pulls from `watermark.initial`
(`2026-01-01T00:00:00Z`).

## Testing

A fake orders API with a fixed clock: rows updated before, during, and after a run;
assert each is loaded exactly once across two runs.

## Superseded

On 2026-02-26 finance found 312 orders from 2026-02-20 to 2026-02-25 missing from the
warehouse. The partner's list endpoint reads a replica, so an order can carry an
`updated_at` before the run start and become visible minutes after the run read that
range. The next run then asks for rows after the run start and never sees it. A
measurement around 02:00 showed visibility lag up to 6 minutes 40 seconds. The
design also tied correctness to the runner's clock. Replaced by watermarks taken from
the data itself, with an overlap window; see the source watermarks spec.
