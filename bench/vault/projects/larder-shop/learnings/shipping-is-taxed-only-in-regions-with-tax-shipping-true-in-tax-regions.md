---
title: Shipping is taxed only in regions with tax_shipping = true in tax/regions.toml
uuid: 93b9f5d3-c477-4442-b5c1-119c36186b04
summary: Each region in tax/regions.toml says whether the shipping charge carries tax and at which
  rate; shipping tax uses the highest rate among the order's goods when shipping_rate = "dominant",
  and a missing region fails checkout with TAX_REGION_UNKNOWN.
created: '2026-05-13T14:50:40Z'
updated: '2026-05-13T14:50:40Z'
---
Regions are listed in `tax/regions.toml`, loaded at start from
`LARDER_TAX_TABLE_PATH` (default `config/tax/regions.toml`):

```toml
[regions.PT-mainland]
standard = 0.23
food_reduced = 0.06
tax_shipping = true
shipping_rate = "dominant"

[regions.PT-azores]
standard = 0.16
food_reduced = 0.04
tax_shipping = true
shipping_rate = "dominant"
```

- `tax_shipping = false`: the shipping line carries no tax.
- `shipping_rate = "dominant"`: shipping takes the highest rate present among the
  goods in the order, so a box of only preserves taxes shipping at the reduced rate,
  and a box with a knife taxes it at the standard rate.
- `shipping_rate = "standard"`: always the standard rate.

The region comes from the shipping address, never the billing address. A postcode
that maps to no region fails checkout with:

```
TAX_REGION_UNKNOWN: no tax region for country PT postcode 9980-000
```

That error means `tax/postcodes.csv` is missing a range, not that the address is
wrong. The 9980 range was missing until May.

Changing a rate is a config change plus a deploy; rates are read once at start.

## Read when

- shipping tax looks wrong on an order
- adding a region or changing a rate
