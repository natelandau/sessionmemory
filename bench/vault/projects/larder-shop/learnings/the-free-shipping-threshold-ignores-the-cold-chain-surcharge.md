---
title: The free shipping threshold ignores the cold-chain surcharge
uuid: b5be19ff-eb5b-4d91-bc6a-32652bd9f710
summary: Free shipping applies when the goods subtotal after discounts reaches
  shipping.free_threshold_cents (6000); the cold-chain surcharge of 895 cents is still charged on a
  free-shipping order and never counts toward the threshold.
created: '2026-06-10T18:50:27Z'
updated: '2026-06-10T18:50:27Z'
---
Shipping is two lines on an order:

- the base rate by weight band, waived when the goods subtotal reaches
  `shipping.free_threshold_cents` (6000, so 60.00 EUR)
- `shipping.cold_chain_surcharge_cents` (895) when any line is cold chain, never
  waived, because the insulated box and gel packs cost the same either way

"Goods subtotal" is the sum of line prices after discount codes, before shipping,
tax-inclusive. A 10% code that takes a 64.00 cart to 57.60 removes free shipping, and
the cart says so:

```
Add 2.40 more for free shipping.
```

The first version compared the threshold against the order total including the
surcharge. A 52.00 cart with cheese (52.00 + 8.95 = 60.95) got free base shipping,
which was not the intent.

The surcharge is one per order, not per chilled item.

`shipping.max_parcel_grams` (20000) splits heavy orders into several parcels; each
parcel past the first adds the base rate again even on free-shipping orders. That is
rare (crates of tinned tomatoes) and shown in the cart.

## Read when

- a customer disputes a shipping charge
- changing shipping prices
