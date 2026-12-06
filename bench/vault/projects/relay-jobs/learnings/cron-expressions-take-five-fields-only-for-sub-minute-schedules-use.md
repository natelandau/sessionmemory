---
title: Cron expressions take five fields only; for sub-minute schedules use @every
uuid: 37ca43c3-cb3d-432e-b4f4-ccabe1cfd38b
summary: cronspec rejects a six-field seconds expression with "cronspec - expected 5 fields,
  got 6"; sub-minute schedules are written as @every 30s, which has a 10 second floor.
created: '2026-02-13T11:02:51Z'
updated: '2026-02-13T11:02:51Z'
---
`cronspec.Parse` accepts the standard five fields (minute, hour, day of month, month,
day of week), the macros `@hourly`, `@daily`, `@weekly`, `@monthly`, `@yearly`, and
`@every <duration>`. A six-field expression with a leading seconds field, as some
libraries accept, fails:

```
cronspec: expected 5 fields, got 6 in "*/30 * * * * *"
```

Seconds were left out on purpose: the scheduler ticks once per
`scheduler.tick_interval` (default 1s), and per-second cron would make the tick the
real resolution anyway.

`@every` takes a Go duration and must be at least 10s, otherwise:

```
cronspec: @every 5s is below the 10s minimum
```

The floor stops a typo from enqueueing a job every few hundred milliseconds.

`L`, `W`, and `#` (last day, nearest weekday, nth weekday) are not supported and fail
with `unsupported character 'L'`.

## Read when

- a schedule expression fails to parse
- someone wants a job every few seconds
