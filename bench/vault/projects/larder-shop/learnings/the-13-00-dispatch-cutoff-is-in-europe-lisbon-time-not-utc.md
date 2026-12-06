---
title: The 13:00 dispatch cutoff is in Europe/Lisbon time, not UTC
uuid: 6ca206e0-a1ff-4bf3-bd62-2fe2fc4011ed
summary: shipping.dispatch_cutoff = "13:00" is interpreted in shipping.timezone (Europe/Lisbon);
  computing it in UTC promised same-day dispatch for orders placed between 13:00 and 14:00 in
  summer, which the warehouse could not meet.
created: '2026-06-10T17:05:44Z'
updated: '2026-06-10T17:05:44Z'
---
The warehouse packs orders placed before 13:00 the same working day. The settings:

```toml
[shipping]
dispatch_cutoff = "13:00"
timezone = "Europe/Lisbon"
```

The first `nextDispatchDate` compared the cutoff with `now.getUTCHours()`. In winter
Lisbon is on UTC, so it was right. From the end of March Lisbon is UTC+1, and an order
at 13:40 local time (12:40 UTC) was promised same-day dispatch. Support had a dozen
"where is my parcel" mails in the first week of June before anyone connected them to
the clock change.

The function now converts `now` to `shipping.timezone` with `Intl.DateTimeFormat`
parts and compares local hour and minute. The test table covers 12:59 and 13:00 on
both sides of each daylight saving change.

Server instances run in UTC and must stay that way; do not set `TZ` on the containers
to fix display issues, because the order timestamps in the database assume UTC.

The cutoff also applies to cold-chain orders, after the weekday rule.

## Read when

- the delivery promise is a day early or late
- touching anything that compares a local time
