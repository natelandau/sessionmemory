---
title: A CRON_TZ= prefix sets a schedule's time zone; scheduler.timezone is only the default
uuid: 48ce51c0-3eef-4f0b-a73b-4e57af89a17d
summary: Prefix an expression with CRON_TZ=Europe/Berlin to evaluate it in that zone;
  without it the schedule uses scheduler.timezone, which defaults to UTC, never the host's
  local zone.
created: '2026-02-25T08:54:40Z'
updated: '2026-02-25T08:54:40Z'
---
A schedule expression may start with a zone:

```
CRON_TZ=America/Chicago 30 6 * * MON-FRI
```

`cronspec.Parse` strips the prefix, loads the zone with `time.LoadLocation`, and
evaluates every field in that zone. An unknown zone fails at parse time:

```
cronspec: unknown time zone "America/Chicag"
```

Without a prefix the schedule uses `scheduler.timezone` from `rjsched.toml`, default
`"UTC"`. The host's `TZ` and `/etc/localtime` are ignored on purpose: two leaders on
hosts with different local zones would otherwise compute different run times for the
same row.

The container image is distroless and carries no zone database, so the binary is
built with `-tags timetzdata` to embed it. Removing that tag makes every non-UTC
schedule fail to load.

## Read when

- a schedule runs at the wrong local hour
- changing the build tags or base image
