---
title: Cron schedules
created: '2026-02-10T09:30:00Z'
updated: '2026-11-03T12:00:00Z'
status: shipped
---
# Cron schedules

Let services declare recurring jobs with cron expressions, evaluated by the elected
leader, so teams can retire their per-service cron containers. Covers the expression
language (`internal/cronspec`), where schedules are stored, how the leader turns them
into jobs, and what happens to runs missed while no leader was up.

## Goals

- Standard five-field cron syntax that existing crontab entries can be pasted into.
- Fixed-interval schedules (`@every 15m`) that do not drift across restarts.
- Per-schedule time zones, with a predictable default that ignores the host.
- Each schedule slot enqueues exactly one job, even if leadership changes hands.
- A configurable policy for slots missed during downtime.

## Non-goals

- Seconds-level cron. The scheduler ticks once per second; anything finer than a
  minute is `@every`, with a 10 second floor.
- Quartz extensions `L`, `W`, `#`, and `?`.
- Schedules created at runtime by application code. Schedules come from config, plus
  pause, resume, and trigger through the admin API.
- Calendars with holidays.

## Design

### Expression language

`cronspec.Parse(expr string) (Schedule, error)` accepts:

- Five fields: minute (0-59), hour (0-23), day of month (1-31), month (1-12 or
  `JAN`-`DEC`), day of week (0-6 or `SUN`-`SAT`, with 7 also Sunday).
- In each field: `*`, a value, a range `a-b`, a list `a,b,c`, and steps `*/n` or
  `a-b/n`.
- Macros: `@yearly` (`@annually`), `@monthly`, `@weekly`, `@daily` (`@midnight`),
  `@hourly`.
- `@every <go duration>`, at least `10s`.
- An optional prefix `CRON_TZ=<IANA zone> ` before any of the above.

Errors name the problem and quote the input:

```
cronspec: expected 5 fields, got 6 in "*/30 * * * * *"
cronspec: unsupported character 'L' in day-of-month field "L"
cronspec: @every 5s is below the 10s minimum
cronspec: unknown time zone "America/Chicag"
```

### Day matching

When both day-of-month and day-of-week are restricted (neither is literally `*`), a
day matches if either matches, as in classic cron. When one is `*`, the other alone
decides. `*/1` counts as restricted. `0 9 1 * MON` therefore runs on the 1st of every
month and on every Monday.

### Time zones

Fields are evaluated in the schedule's zone: the `CRON_TZ=` prefix if present, else
`scheduler.timezone` (default `"UTC"`). The host's `TZ` and `/etc/localtime` are
never consulted, so two replicas on differently configured hosts compute the same
times. The binary embeds the zone database (`-tags timetzdata`) because the runtime
image has none.

### Daylight saving

`Schedule.Next(after)` steps through absolute time and checks the wall clock in the
zone at each candidate.

- **Repeated hour** (clocks go back): a wall-clock time that occurs twice matches
  only the first time. `Next` skips a candidate whose wall-clock date, hour, and
  minute equal the previous match's but whose UTC offset differs.
- **Skipped hour** (clocks go forward): a fixed hour and minute that does not exist
  that day matches at the first instant after the gap, so `30 2 * * *` in
  Europe/Berlin runs at 03:00 on the spring-forward day. Ranges and steps get no run
  for slots inside the gap.

Both rules match classic cron. They were added on 2026-11-02 and 2026-11-03 after a
billing schedule ran twice on a fall-back night; before that the spec said only that
DST "follows from absolute time".

### @every anchoring

`@every` schedules count from `relay_schedules.anchor_at`, set to `created_at`:
`next = anchor + ceil((after - anchor) / interval) * interval`. Restarts and failovers
do not move the series. Changing the interval resets the anchor to the time of the
change.

### Storage

```sql
CREATE TABLE relay_schedules (
  name              text PRIMARY KEY,
  expr              text NOT NULL,
  kind              text NOT NULL,
  queue             text NOT NULL DEFAULT 'default',
  payload           jsonb NOT NULL DEFAULT '{}',
  misfire_policy    text,
  next_run_at       timestamptz NOT NULL,
  last_enqueued_for timestamptz,
  anchor_at         timestamptz NOT NULL,
  paused_at         timestamptz,
  created_at        timestamptz NOT NULL DEFAULT now()
);
```

Schedules are declared in `rjsched.toml`:

```toml
[[schedule]]
name = "cleanup_tmp"
expr = "*/5 * * * *"
kind = "cleanup_tmp"
queue = "maintenance"
misfire_policy = "skip"

[[schedule]]
name = "report_daily"
expr = "CRON_TZ=America/Chicago 30 6 * * MON-FRI"
kind = "report_daily"
```

On becoming leader, `rjsched` upserts every configured schedule by name and deletes
rows whose name is no longer configured, logging
`schedule <name>: removed from config, deleting`. Names match `^[a-z0-9_]{1,64}$`.
Because every replica may become leader, all replicas must carry the same schedule
list; a mismatch makes schedules appear and disappear with leadership. `rjsched`
logs a hash of the schedule list at start to make that visible.

### The tick

Every `scheduler.tick_interval` (1s), the leader selects schedules with
`next_run_at <= now() AND paused_at IS NULL`, and for each one, in its own
transaction:

1. Computes the slots between `next_run_at` and now and applies the misfire policy.
2. Inserts the job (or jobs) with `metadata.scheduled_for` set to the slot time.
3. Updates `last_enqueued_for` and `next_run_at` with a compare-and-set on
   `last_enqueued_for < slot`.

If the compare-and-set matches no row, another leader already took that slot; the
transaction rolls back, and the loser logs
`schedule <name>: slot <time> already enqueued by another leader` at DEBUG. This
keeps one job per slot even if election ever fails.

Before each enqueue the tick checks that its leadership context is still valid, so a
leader that lost the lock mid-tick stops at once.

### Misfire policy

A slot is missed when `next_run_at` is more than one interval in the past, which
happens after downtime without a leader, or after a pause.

| Policy | Behavior |
| --- | --- |
| `skip` | Enqueue nothing for missed slots; move to the next future slot |
| `run_once` | Enqueue one job for the most recent missed slot |
| `catch_up` | Enqueue one job per missed slot, oldest first, at most `catch_up_limit` |

The default is `scheduler.misfire_policy = "run_once"`; each schedule may override
it. `scheduler.catch_up_limit` (default 10) keeps only the most recent slots. It was
added on 2026-07-02 after a week without a leader made a minutely `catch_up` schedule
enqueue 10,080 jobs at once. Dropped slots are logged as
`schedule <name>: misfire catch_up enqueued 10 of 10080 missed runs` and counted in
`relay_schedule_misfires_total`.

### Pause, resume, trigger

Through the admin API and `rjctl schedule`:

- `pause` sets `paused_at`. `next_run_at` stays put.
- `resume` clears it; the next tick treats the gap as misfired slots. With
  `skip_missed=true`, `next_run_at` is recomputed from now first.
- `trigger` enqueues one job now with `scheduled_for` null, without touching
  `next_run_at`.

## Alternatives considered

- An existing cron library. The ones evaluated either compute times in the host's
  local zone or treat both day fields with AND, and none exposed a way to fix DST
  behavior without forking. The parser is about 400 lines plus tests.
- Storing schedules only in config, never in the database. Rejected: `next_run_at`
  and `last_enqueued_for` must survive leader changes, and the admin API needs to
  pause schedules without a deploy.

## Testing

- A table of 120 expressions with expected next times, including both day-field
  combinations, steps over ranges, month and weekday names, and `7` as Sunday.
- `TestNextFallBack` and `TestNextSpringForward` for New York, London, Berlin, and
  Sydney transitions in 2026 and 2027.
- `TestEveryAnchor` restarts the scheduler at random points and asserts the slot
  series is unchanged.
- A database test runs two schedule loops with election disabled for 10 minutes of
  fake time on a `* * * * *` schedule and asserts exactly one job per slot. This is
  the test for the compare-and-set on `last_enqueued_for`.
- A build test loads `America/Chicago`, `Europe/Berlin`, and `Australia/Sydney` with
  `ZONEINFO` unset and fails if the zone database was not embedded.

## Rollout

Shipped 2026-02-13 in v0.3.0 with two schedules from one service. Anchoring and
`CRON_TZ=` followed on 2026-02-25, the compare-and-set guard on 2026-03-05,
`catch_up_limit` on 2026-07-02, and the daylight saving rules on 2026-11-03. By
November, 41 schedules from 9 services ran through relay-jobs and the last per-service
cron container was removed.
