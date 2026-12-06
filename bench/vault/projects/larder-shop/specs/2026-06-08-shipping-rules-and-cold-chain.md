---
title: Shipping rules and cold chain
created: '2026-06-08T09:00:00Z'
updated: '2026-06-24T11:00:00Z'
status: shipped
---
# Shipping rules and cold chain

Price shipping by weight, give an honest dispatch date at checkout, and keep chilled
products cold from the warehouse to the door.

## Goals

- The dispatch date shown at checkout is the date the parcel actually leaves.
- Chilled products never spend a weekend in a carrier depot.
- Free shipping rules that customers and support can explain in one sentence.
- No parcel over the carrier's weight limit.

## Non-goals

- Choosing between carriers. One carrier serves all regions.
- Delivery time slots.
- Click and collect.
- Live carrier rate lookup. Rates are a table.

## Background

Through May the shop promised next-day dispatch for every order before 13:00 and
charged one flat rate. In late May three cheese parcels dispatched on a Thursday sat in
a depot over the weekend and arrived warm. Gel packs in the insulated boxes are rated
for 48 hours. Also in the first week of June, support received about a dozen "where is
my order" messages for orders placed between 13:00 and 14:00 local time and promised
same-day dispatch.

## Design

### Configuration

```toml
[shipping]
timezone = "Europe/Lisbon"
dispatch_cutoff = "13:00"
dispatch_days = ["mon", "tue", "wed", "thu", "fri"]
cold_chain_days = ["mon", "tue", "wed"]
free_threshold_cents = 6000
cold_chain_surcharge_cents = 895
max_parcel_grams = 20000
```

Closures (public holidays, stocktake) are listed in `shipping/closures.toml` as
dates.

### Weight bands

Base rates by total parcel weight, per region, in `shipping/rates.toml`:

| Weight          | Mainland | Azores and Madeira |
| --------------- | -------- | ------------------ |
| up to 2 kg      | 4.90     | 9.90               |
| 2 to 5 kg       | 6.90     | 14.90              |
| 5 to 10 kg      | 8.90     | 21.90              |
| 10 to 20 kg     | 12.90    | 34.90              |

Weight is the sum of `variants.weight_grams` times quantity, plus packaging: 300 g
per parcel, 1,200 g for an insulated cold-chain box.

### Parcels

An order heavier than `max_parcel_grams` (20 kg) is split into parcels by a
first-fit decreasing packing on weight. Each parcel past the first adds its own base
rate, even on free-shipping orders; the cart shows "This order ships in 2 parcels".
Cold-chain items always go in their own insulated parcel; that parcel counts toward
the split.

### Dispatch date

`nextDispatchDate(order, now)`:

1. Convert `now` to `shipping.timezone` with `Intl.DateTimeFormat` parts. Never
   compare against UTC hours: Lisbon is UTC+1 from the end of March to the end of
   October.
2. If the local time is before `dispatch_cutoff` and today is a dispatch day and not
   a closure, the candidate is today; otherwise the next dispatch day.
3. If any line is `cold_chain`, move forward to the first day in `cold_chain_days`
   that is not a closure.

Server containers stay on UTC. Setting `TZ` would change how order timestamps are
written.

### Cold chain

Variants carry `cold_chain boolean NOT NULL DEFAULT false`. Mixed orders are not
split by temperature for dispatch timing: the whole order waits for a cold-chain day,
because customers did not want two parcels and two charges. The cart warns when a
cold-chain line delays the rest of the order by more than 2 days:

```
Chilled items ship Monday to Wednesday. Your order ships Monday 15 June.
```

`cold_chain_surcharge_cents` (895) is added once per order when any line is cold
chain. It pays for the insulated box and gel packs and is never waived.

### Free shipping

The base rate of the first parcel is waived when the goods subtotal reaches
`free_threshold_cents` (60.00 EUR). Goods subtotal means line prices after discount
codes, tax-inclusive, without shipping or surcharge. The cart shows the gap: "Add
2.40 more for free shipping."

A free-shipping discount code waives the base rate the same way and also leaves the
surcharge.

### Display

Checkout step 2 shows the dispatch date, the estimated delivery date (dispatch plus
the region's transit days: mainland 1, islands 3), and each shipping line. Delivery
estimates skip Sundays.

## Alternatives considered

- **Ship chilled items on any day with more gel packs.** Packs rated for 72 hours
  exist but double the box weight and cost; a Friday dispatch can still sit until
  Tuesday after a Monday holiday.
- **Split mixed orders into an ambient parcel now and a chilled one later.** Two base
  rates, two deliveries; customers asked for one parcel in a survey of 300 orders.
- **Free threshold on the order total including surcharge.** What the first version
  did by mistake; a 52.00 cart with cheese got free base shipping.

## Error handling

- An order with a variant missing `weight_grams` cannot reach checkout; the variant
  cannot be enabled without a weight.
- A destination postcode not in `shipping/rates.toml` regions fails at the address
  step with the same message as a missing tax region.
- A single item over 20 kg (none exist today) fails with `ITEM_TOO_HEAVY` rather
  than producing an unshippable parcel.

## Testing

- `dispatch-date.test.ts` table: 12:59 and 13:00 local time on both sides of each
  daylight saving change; Friday afternoon ambient and cold chain; Wednesday after the
  cutoff with a cold-chain line (moves to Monday); a closure on a Monday with a
  cold-chain line (moves to Tuesday).
- Free threshold: 59.99 and 60.00 goods; 64.00 with a 10% code (57.60, not free);
  52.00 with cheese (not free, surcharge charged).
- Parcels: 19.9 kg one parcel; 20.1 kg two; cold-chain items in their own parcel.
- Rates table for every band edge in both region groups.

## Operational notes

- The warehouse prints the dispatch date on the packing slip; if a slip and the
  checkout disagree, the checkout computation is the one to fix.
- Adding a closure: edit `shipping/closures.toml` and deploy. Cached product pages
  do not show dispatch dates, so no purge is needed.
- Cold-chain parcels go to the carrier's chilled service code `CH48`; ambient parcels
  use `ST`. The label export maps from the parcel's `cold_chain` flag.

## Carrier integration

The carrier is called once per order, after payment, to create a shipment:

- request: parcel weights, the service code per parcel (`CH48` or `ST`), and the
  address
- response: tracking numbers and a label PDF per parcel, stored under
  `orders/<order id>/labels/`

The call runs in the `crateloop` job `create-shipments` with up to 5 attempts and
exponential backoff from 30 seconds, so a carrier outage delays labels, never orders.
Orders without labels by 12:30 local time on their dispatch day trigger the
`ShipmentsMissingLabels` alert, leaving the warehouse 30 minutes before the cutoff.

Tracking numbers are emailed to the customer when the carrier first scans the parcel,
reported through the carrier's tracking webhook at `/hooks/carrier`, which is signed
with its own secret, `LARDER_CARRIER_WEBHOOK_SECRET`.

## Address validation

The address step checks the postcode format per region (`NNNN-NNN`) and that the
postcode maps to both a tax region and a shipping region. It does not validate
streets; the carrier corrects minor errors. A parcel returned as undeliverable is
reshipped once at the shop's cost if the address was valid by these rules.

## Metrics

- `larder_dispatch_promise_misses_total`: orders whose actual dispatch date, from the
  warehouse scan, was later than the promised one. Target under 1% per week. In the
  first two weeks after the cutoff fix it was 0.3%, all on the day of a carrier strike.
- `larder_cold_chain_orders_total` by dispatch weekday, to confirm nothing chilled
  leaves on Thursday or Friday.
- Average parcel weight by region, used when renegotiating rates.

## Returns

Ambient items can be returned within 14 days with a prepaid label from the account
area. Cold-chain items cannot be returned for food safety reasons; a problem with a
chilled item is refunded or replaced on a photo, without a return. The return label
is the carrier's `RT` service and costs the shop 4.20 on the mainland.

## Rollout

The `cold_chain` column shipped on 2026-06-03 through a `brinejar` migration with a
`DEFAULT false`, after a first version without a default failed the deploy with
`BRJ012`. Dispatch days, the local-time cutoff fix, and the free threshold fix shipped
on 2026-06-10. Parcel splitting shipped on 2026-06-24.

Rates in `shipping/rates.toml` were last revised on 2026-06-24, when the carrier raised
island rates by 1.00 per band; mainland rates are unchanged since launch. Island transit stays at 3 days in the estimates.
