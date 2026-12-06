---
title: Money amounts are integer minor units and Money.add throws on a float
uuid: 6c558ffd-965e-427c-946a-97db2fd9d4be
summary: Every price, total, and discount in larder-shop is an integer count of cents; Money.add
  and Money.multiply throw MoneyError when given a non-integer, which is how a summed cart total of
  12.990000000000002 was caught.
created: '2026-01-08T10:42:17Z'
updated: '2026-01-08T10:42:17Z'
---
All money in the shop is a `Money` value from `packages/money`: `{ cents: number,
currency: "EUR" }`. `cents` is always an integer. Prices in Postgres are `integer`
columns named `*_cents`, never `numeric` and never floats.

The first catalog seed stored `price` as a decimal string and the listing summed
`parseFloat` results. A cart of three items at 4.33 each showed a total of
12.990000000000002, and the tax line was then off by one cent after rounding.

`Money.add`, `Money.subtract`, and `Money.multiply` now check their inputs with
`Number.isInteger` and throw:

```
MoneyError: non-integer amount 12.990000000000002 (expected integer minor units)
```

Multiplying by a quantity is fine. Multiplying by a rate (tax, a percentage discount)
goes through `Money.applyRate(rate, rounding)`, which takes an explicit rounding mode
and returns an integer. There is no way to get a fractional cent out of the type.

Formatting for display is `formatMoney(m, locale)` in the view layer. Never format in
SQL or in the API: the API returns `{ cents, currency }` objects.

## Read when

- a total is off by one cent
- adding a new price, fee, or surcharge column
- a MoneyError appears in a log
