---
title: Leaving checkout releases the hold at once instead of waiting 15 minutes
uuid: 0538554b-6eb9-4471-886d-1ef7b4cc0c78
summary: The cart page and the "Back to cart" link call releaseHold for the visitor's held
  reservations, so stock abandoned mid-checkout returns immediately; on Black Friday 86 limited
  panettone sat in abandoned holds while the product showed sold out.
created: '2026-11-29T10:05:47Z'
updated: '2026-11-29T10:05:47Z'
---
The limited run of 300 chestnut panettone went on sale at 09:00 on 2026-11-27. At
09:06 the product page showed "Sold out" while 86 of the 300 sat in `held`
reservations: customers had started checkout, gone back to the cart to
change something, and started checkout again. Each restart created a new hold and the
old one waited out its 15 minutes.

Changes:

- Visiting the cart page with an active hold, or using "Back to cart", calls
  `releaseHold(checkoutSessionId)`, which moves `held` rows to `released` and returns
  the stock in one transaction.
- Starting checkout with an existing `held` reservation for the same cart reuses it
  and only reserves the difference.
- A product page shows "Sold out" only when `available = 0` and no hold expires in the
  next 2 minutes; otherwise "Almost gone, check back in a few minutes".

`reservation.hold_minutes` stayed at 15. Shortening it would hurt customers who are
actually paying, and the problem was abandoned holds, not long ones.

Holds in `payment_processing` are never released by this path.

## Read when

- a product shows sold out while orders are below stock
- changing what the cart page does on load
