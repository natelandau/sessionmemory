---
title: Cold-chain orders dispatch only Monday to Wednesday
uuid: bcc409ae-6e9b-4a9a-baa8-8b37611d46c3
summary: Orders containing a cold_chain variant ship only on shipping.cold_chain_days (mon, tue, wed)
  so a chilled parcel never sits in a carrier depot over a weekend; checkout shows the next eligible
  dispatch date instead of the usual next-day promise.
created: '2026-06-10T15:40:18Z'
updated: '2026-06-10T15:40:18Z'
---
Fresh cheese, cured meats, and butter are flagged `cold_chain = true` on the variant.
They go in an insulated box with gel packs rated for 48 hours.

A Thursday dispatch can reach the customer on Saturday, or sit in a depot until
Monday if the carrier misses the Saturday round. In late May three Thursday parcels
of cheese arrived warm after a weekend in a depot. Now:

```toml
[shipping]
cold_chain_days = ["mon", "tue", "wed"]
```

`nextDispatchDate(order, now)` returns the first day on or after the normal dispatch
day that is in `cold_chain_days` when any line is cold chain. The checkout's delivery
estimate reads from it:

```
Chilled items ship Monday to Wednesday. Your order ships Monday 15 June.
```

Mixed orders are not split; the whole order waits, because customers did not want
two parcels and two shipping charges. The cart page warns when a cold-chain item
delays non-chilled items by more than 2 days.

Holidays come from `shipping/closures.toml` and push the date further.

## Read when

- a customer asks why an order did not ship
- changing dispatch rules or carrier days
