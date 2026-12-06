---
title: Discount code entry is case-insensitive and limited to 10 tries an hour
uuid: 59cfad78-e5ac-48e1-b01d-f88845b92582
summary: Codes are stored uppercase and input is trimmed and uppercased before lookup; a session
  that tries more than discount.max_attempts_per_hour (10) wrong codes gets 429 DISCOUNT_RATE_LIMITED
  until the hour rolls over.
created: '2026-08-19T19:05:52Z'
updated: '2026-08-19T19:05:52Z'
---
A newsletter printed `Summer10` while the code was created as `SUMMER10`, and lookups
were exact. About 140 customers got "This code is not valid".

Now:

- the admin stores codes uppercase and rejects lowercase input at creation
- `applyDiscount` trims whitespace, removes inner spaces, and uppercases before the
  lookup, so `summer 10` works
- `discount_codes.code` has a unique index on `upper(code)`

Because guessing became slightly easier, wrong attempts are counted per session in
the `discount_attempts` table. More than `discount.max_attempts_per_hour` (10) wrong
codes in a rolling hour returns:

```
429 {"code":"DISCOUNT_RATE_LIMITED","retry_after_seconds":1800}
```

Correct codes do not count. The limit is per session, plus a separate limit of 50
per hour per client IP address for sessions that rotate cookies.

Codes are at least 6 characters from an alphabet without `0`, `O`, `1`, and `I`, so
generated single-use codes are easy to type from print.

## Read when

- customers report a printed code does not work
- the discount endpoint returns 429
