---
title: Tax is rounded per line with half-even rounding, not once per order
uuid: 3ead1a5c-0c44-4e9a-adb9-d20d93a994a9
summary: tax.rounding is "line" and each order line's tax is rounded half-even to the cent before
  summing, which matches the invoices the accounting system produces; rounding once on the order
  total differed by up to 2 cents on large carts.
created: '2026-05-13T13:15:21Z'
updated: '2026-05-13T13:15:21Z'
---
Prices on the shop are shown tax-inclusive. The tax inside a line is

```
lineTax = round_half_even(lineGross * rate / (1 + rate))
```

computed by `Money.applyRate(rate, "half-even")` on each line, then summed.

The first tax module summed the gross of all lines per rate and rounded once. That
is a legal method too, but the accounting system that receives orders rounds per
line, and the monthly reconciliation flagged 214 orders where the two disagreed by 1
or 2 cents.

`tax.rounding` in `larder.toml` accepts `"line"` (default) and `"invoice"`. Keep
`"line"` unless the accounting export changes.

Half-even rather than half-up because the accounting system uses it, and on an
order with many lines whose exact tax ends in half a cent, half-up drifts upward by
one cent per such line. The rate math runs on integer cents times a rational rate, so
"exactly half a cent" is detected exactly, not through floating point.

The test table `tax-rounding.test.ts` holds the 214 reconciliation orders as
fixtures, with the accounting system's numbers as expected values.

## Read when

- the order total disagrees with the invoice by a cent
- changing tax calculation
