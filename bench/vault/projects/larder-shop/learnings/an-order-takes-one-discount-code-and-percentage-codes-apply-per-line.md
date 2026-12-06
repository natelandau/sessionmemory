---
title: An order takes one discount code and percentage codes apply per line before tax
uuid: e1352e5e-14a2-4914-8f94-8f15b0608edd
summary: Applying a second code returns DISCOUNT_ALREADY_APPLIED; a percentage code reduces each
  eligible line's gross price and tax is computed on the reduced price, and fixed-amount codes are
  spread across eligible lines by value.
created: '2026-08-19T17:20:14Z'
updated: '2026-08-19T17:20:14Z'
---
Discount codes are one per order. A second code fails with:

```
409 {"code":"DISCOUNT_ALREADY_APPLIED","applied":"SUMMER10"}
```

and the cart offers "Replace SUMMER10 with AUTUMN5?". Stacking was left out because
two percentage codes made order totals hard for support to explain, and because
marketing has never needed it.

How a code reduces the order:

- **Percentage** (`kind = "percent"`): each eligible line's gross is reduced by the
  percentage, rounded half-even per line. Tax is then computed on the reduced gross,
  so the tax shown on the invoice is the tax actually charged.
- **Fixed amount** (`kind = "amount"`): spread across eligible lines in proportion to
  their gross, with the rounding remainder put on the largest line, then tax per
  line.
- **Free shipping** (`kind = "shipping"`): waives the base shipping rate only; the
  cold-chain surcharge stays.

Eligibility comes from `discount_codes.include_categories` and
`exclude_categories`. Gift cards are never eligible.

Applying a code bumps `carts.version`, so a payment intent made before the code is
cancelled and a new one created.

## Read when

- a discount total looks wrong
- adding a new kind of discount
