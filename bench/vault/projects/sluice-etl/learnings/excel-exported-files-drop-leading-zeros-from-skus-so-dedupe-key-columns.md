---
title: Excel-exported files drop leading zeros from SKUs, so dedupe key columns use strip_leading_zeros
uuid: 1a81bbc7-7101-4383-864d-ea7eb1139a57
summary: The same product arrived as 00123 from the feed and as 123 from a hand-edited file, which
  made two dedupe keys; normalizing key columns with strip_leading_zeros makes them one.
created: '2026-04-14T16:50:12Z'
updated: '2026-04-14T16:50:12Z'
---
When the prices vendor's staff fix a file by hand, they open it in a spreadsheet and
save it again. The spreadsheet turns SKU `00123` into the number `123`.

Dedupe hashes the key columns, so `("00123", 2026-04-10)` and
`("123", 2026-04-10)` were different keys and both rows were loaded.

Key columns now take a normalization:

```toml
[sources.vendor_prices.dedupe]
key = ["vendor_sku", "price_date"]
normalize = { vendor_sku = ["strip", "strip_leading_zeros", "casefold"] }
```

Normalization only changes the key hash input. The stored `vendor_sku` value keeps the
form the latest row had.

`strip_leading_zeros` keeps a single `0`. A SKU made only of zeros stays `0`.

The warehouse key on `mart.fact_vendor_prices` uses the same normalized value, stored
in `sku_key`. A key column added later needs both changes.

## Read when

- the same product appears twice with and without leading zeros
- adding a dedupe key column
