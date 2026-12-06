---
title: Inventory reservations
summary: Reserve stock with one conditional update when checkout starts and hold it until
  the order is written or the hold expires, so the last unit of a product is sold once.
created: '2026-03-16T09:00:00Z'
updated: '2026-11-29T15:30:00Z'
status: shipped
---
# Inventory reservations

Hold stock for a customer from checkout start until the order is written or the hold
expires, so that the last unit of a product is sold once and a customer who is paying
does not lose the item to someone who started later.

## Goals

- Never sell more units than `inventory.available` allows, under any concurrency.
- A customer in checkout keeps their items for a predictable time, shown on the page.
- A customer whose payment is in progress never loses their items, however slow the
  bank.
- Abandoned holds return stock quickly, so a limited product does not look sold out
  while units sit in forgotten checkouts.

## Non-goals

- Back orders and pre-orders.
- Multiple warehouses. There is one stock pool per variant.
- Reserving stock while items sit in the cart, before checkout.

## Background

Before this spec, checkout read `available`, compared it in TypeScript, and wrote the
new value at order time. On 2026-03-17 two orders were paid for the last tin of smoked
paprika within one minute.

## Design

### Tables

```
inventory (variant_id primary key, available integer, on_hand integer,
           CHECK (available >= 0))
stock_reservations (id, variant_id, cart_id, checkout_session_id, quantity,
                    state, reserved_until, created_at, updated_at)
```

`on_hand` is what the warehouse counts. `available` is `on_hand` minus everything held
or committed and not yet shipped. Only reservation code and the warehouse sync change
`available`.

### Reserving

`reserveStock(checkoutSessionId, lines)` runs in one transaction. Lines are sorted by
`variant_id` so two checkouts holding the same two variants lock rows in the same
order and cannot deadlock. For each line:

```sql
UPDATE inventory
   SET available = available - $2
 WHERE variant_id = $1
   AND available >= $2
RETURNING available;
```

Postgres re-evaluates the `WHERE` after waiting for a concurrent update's lock, so a
second checkout for the last unit sees `available = 0` and updates no rows. Zero rows
means the line cannot be covered: the transaction rolls back and checkout returns
`409 {"code":"OUT_OF_STOCK","variant_id":...,"requested":...}`. The error names every
line that failed, found by a follow-up read after the rollback.

On success a `stock_reservations` row per line is inserted with state `held` and
`reserved_until = now() + reservation.hold_minutes` (15).

The updates for all lines are sent as a pipeline in one round trip. A 31-line
reservation takes about 22 ms.

### Reuse on restart

Starting checkout when the cart already has `held` reservations for the same checkout
session reuses them. Only quantity differences are reserved or released. Without
this, a customer who went back to the cart and started again held the stock twice.

### States

| State                | Meaning                                       | Leaves by                    |
| -------------------- | --------------------------------------------- | ---------------------------- |
| `held`               | checkout in progress                          | expiry, release, payment     |
| `payment_processing` | customer submitted payment                    | order written, payment fails |
| `committed`          | order written; stock is gone                  | never                        |
| `released`           | stock returned to `available`                 | never                        |
| `needs_review`       | payment still unsettled after the grace       | manual action in the admin   |

### Expiry and the sweeper

The `crateloop` job `release-expired-holds` runs every
`reservation.sweep_interval_seconds` (60). It releases `held` rows past
`reserved_until`, adding their quantity back to `available` in the same transaction.

It never releases `payment_processing`. A `payment_processing` row past its time gets
`reserved_until` pushed forward by `reservation.processing_grace_minutes` (30), and
after that grace it moves to `needs_review`, listed in the admin's stuck payments
page. A customer whose bank challenge took 17 minutes had their unit released and sold
to someone else under the first version of the sweeper.

### Releasing on return to the cart

Visiting the cart page with an active hold, or following "Back to cart" from
checkout, calls `releaseHold(checkoutSessionId)`, which moves that session's `held`
rows to `released` at once. `payment_processing` rows are untouched.

### Countdown

The checkout page embeds `reserved_until` and the server's `now`; the client counts
down from those, so reloading does not reset the clock. At zero the page calls
`POST /checkout/rehold`, which renews the hold once for another
`reservation.hold_minutes` if stock is still available. A second expiry returns the
customer to the cart with "Your hold expired".

### Product page stock

Product and listing pages show "Sold out" only when `available = 0` and no `held`
reservation for the variant expires within 2 minutes. Otherwise a variant at 0 shows
"Almost gone, check back in a few minutes". These badges are cached for up to
`render_cache.ttl_seconds`; add to cart and checkout always check live stock.

## Alternatives considered

- **`SELECT ... FOR UPDATE` then check in code.** Correct, but two statements per
  line and easy to get wrong in a later edit. The conditional update is one statement
  that cannot be split.
- **Serializable isolation.** Correct, but retries on serialization failures would
  surface to customers at peak.
- **Shorter holds.** Considered after Black Friday. Rejected: 95% of completed
  checkouts finish in 6 minutes, and the Black Friday problem was abandoned holds,
  not long ones.
- **Reserve at add to cart.** Carts live 30 days; stock would be locked by carts
  nobody returns to.

## Error handling

- `OUT_OF_STOCK` at checkout start lists the lines and offers to reduce them to what
  is available.
- A hit on `CHECK (available >= 0)` is a bug: some path changed stock without
  `reserveStock`. It is logged at error level with the variant id and the statement.
- `needs_review` rows raise the `StuckPaymentHolds` alert when any is older than 1
  hour.

## Testing

- Two connections reserve the last unit concurrently; exactly one succeeds. Uses a
  barrier so both statements are in flight at once.
- Two checkouts with the same two variants in opposite cart order: no deadlock over
  200 iterations.
- Sweeper with a fake clock: releases `held` at 15 minutes and 1 second; extends
  `payment_processing` by 30 minutes; moves it to `needs_review` after the grace.
- Restart reuse: start, back to cart (release), start again: one set of holds.
- Countdown: a reload at minute 10 shows 5 minutes remaining.
- Reservation tests rely on row locks across two connections, which is why database
  tests get a schema per file rather than truncation between tests.

## Operational notes

- `larder-admin stock holds <variant>` lists current reservations for a variant with
  state, cart, and expiry.
- The sweeper's run time is logged; on Black Friday its longest run was 1.8 seconds.
  In the September load test it handled 2,100 expired holds in 0.9 seconds.
- The warehouse sync adjusts `on_hand` and `available` together by the counted
  difference; it never sets `available` to an absolute value, since that would erase
  holds.
- A limited product release should be tested with `larder-admin stock simulate
  --variant <id> --buyers 400` on staging before launch.

## Metrics

- `larder_reservations_held` gauge by state, sampled every minute.
- `larder_reservation_out_of_stock_total` by variant, used to spot products that
  sell out often.
- `larder_reservation_hold_seconds` histogram of time from `held` to `committed` or
  `released`; its 95th percentile for committed holds is about 6 minutes.

## Warehouse sync

The warehouse system sends stock counts every 15 minutes as differences per SKU. The
sync applies each difference to `on_hand` and `available` in one statement. A
difference that would make `available` negative (more held than the warehouse now
counts) sets `available` to 0 and logs `stock sync: SKU ... short by N with holds`,
and support contacts the affected customers if their orders cannot be filled.

## Rollout

Shipped 2026-03-18, the day after the paprika oversell. The release-on-return and
hold reuse changes shipped on 2026-11-28 after the Black Friday panettone, when 86 of
300 units sat in abandoned holds while the product page showed "Sold out". A replay
with the changes peaked at 19 held units.

No oversell has been recorded since the conditional update shipped.
