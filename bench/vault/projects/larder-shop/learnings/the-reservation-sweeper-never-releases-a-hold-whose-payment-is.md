---
title: The reservation sweeper never releases a hold whose payment is processing
uuid: b2efdb62-23c9-4e90-be94-c98873c0d984
summary: release-expired-holds skips reservations in state payment_processing and extends them by
  reservation.processing_grace_minutes (30); releasing them let a slow bank challenge complete a
  payment for stock already sold to someone else.
created: '2026-03-18T18:10:49Z'
updated: '2026-03-18T18:10:49Z'
---
Reservations live in `stock_reservations` with a `state`:

- `held`: created at checkout start, expires at `reserved_until`.
- `payment_processing`: set when the customer submits payment.
- `committed`: the order was written; the stock is gone for good.
- `released`: returned to `inventory.available`.

The `crateloop` job `release-expired-holds` runs every
`reservation.sweep_interval_seconds` (60) and releases `held` rows past
`reserved_until`.

The first version released any row past `reserved_until`, regardless of state. A
customer whose card needed a bank challenge took 17 minutes to finish it. The hold
was released at minute 15, another customer bought the unit, and then the first
payment succeeded for stock that no longer existed.

Now the sweeper only touches `held`. A `payment_processing` row past its time gets
`reserved_until` pushed forward by `reservation.processing_grace_minutes` (30) and a
log line `hold extended: payment processing (cart crt_..., variant 4121)`. If the
payment has still not settled after the grace, the reservation goes to
`needs_review` and appears in the admin's stuck payments list. It is never released
automatically from that state.

## Read when

- changing reservation states or the sweeper
- a payment succeeded for sold-out stock
