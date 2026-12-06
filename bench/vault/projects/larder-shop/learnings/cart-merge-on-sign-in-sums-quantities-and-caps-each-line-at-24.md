---
title: Cart merge on sign-in sums quantities and caps each line at 24
uuid: 02ce5c2a-d8d6-49f5-b34d-2a6283a9ef57
summary: When a visitor with an anonymous cart signs in to an account that already has a cart, lines
  for the same variant are summed and capped at cart.max_quantity_per_line (24), and the cart page
  shows a notice naming the reduced lines.
created: '2026-02-11T12:20:03Z'
updated: '2026-02-11T12:20:03Z'
---
`mergeCarts(anonymous, account)` in `packages/cart` runs inside the sign-in
transaction. Rules:

- The account cart survives; the anonymous cart is marked `merged_into` and its
  cookie is replaced.
- Lines for the same variant are summed, then capped at
  `cart.max_quantity_per_line` (default 24).
- Lines only in one cart are copied as they are.
- If the merged cart would exceed `cart.max_lines` (50), the anonymous cart's lines
  are added newest first until the limit, and the rest are dropped.

Any reduction is recorded in `cart_notices`, and the cart page shows it once:

```
Some quantities were reduced to 24, the most we can send of one item.
```

The first version replaced the account cart with the anonymous one. A customer who
had built a cart on a laptop, then browsed on a phone and signed in, lost the laptop
cart. Summing was chosen over "keep the larger quantity" because the two carts are
usually built on purpose on different devices.

Merging bumps `carts.version`, which invalidates any payment attempt started for the
account cart before sign-in.

## Read when

- a customer reports a changed cart after signing in
- changing cart limits
