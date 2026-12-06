---
title: Pantry box subscriptions
summary: Sell a curated monthly box as a subscription that decides substitutions before the
  renewal charge and writes an ordinary order after it, until the customer pauses or cancels.
created: '2026-11-23T09:00:00Z'
updated: '2026-12-02T15:00:00Z'
status: draft
---
# Pantry box subscriptions

Sell a monthly "pantry box": a curated box of 6 to 8 products chosen by the shop,
charged and shipped automatically each month until the customer pauses or cancels.

## Goals

- A customer subscribes once and receives a box every month without visiting the
  shop.
- The box is never charged for items that cannot be shipped; substitutions are
  decided before the charge, not after.
- Skipping a month, pausing, and cancelling are self-service and take effect on the
  next renewal.
- A failed card never silently ends a subscription; the customer is told and given
  time to fix it.
- Stock for boxes is planned, so a subscription renewal never takes the last unit a
  shop customer was about to buy.

## Non-goals

- Customer-chosen box contents. The box is curated; customers can only exclude
  allergens.
- Weekly or quarterly frequencies. Monthly only for the first version; 340 customers
  asked support about a monthly box during Black Friday, none about other cadences.
- Gifting a subscription to someone else. A later version.
- Subscriptions to individual products ("a bag of coffee every two weeks").

## Background

The shop's gift boxes sell well in December and poorly the rest of the year. A
monthly box gives a steady order volume that the warehouse can plan for, and the
shop's suppliers offer better prices for committed monthly quantities.

## Design (draft)

### Plans and boxes

```
subscription_plans (id, name, price_cents, cold_chain, active)
box_editions (id, plan_id, month, published_at)        -- month: '2027-01'
box_edition_items (edition_id, variant_id, quantity, allergen_tags)
subscriptions (id, account_id, plan_id, state, renews_on, payment_method_ref,
               allergen_exclusions, skip_months, created_at)
renewals (id, subscription_id, month, state, order_id NULL, charge_attempts)
```

Two plans at launch: "Pantry" (ambient, 39.00 EUR) and "Pantry Chilled" (includes
cheese or charcuterie, 49.00 EUR plus the cold-chain surcharge of 8.95). Prices
include shipping; plans are taxed like gift boxes, with the computed category from
the edition's items.

### States

| State       | Meaning                                         |
| ----------- | ----------------------------------------------- |
| `active`    | renews on `renews_on`                           |
| `paused`    | no renewals until resumed; keeps its day        |
| `past_due`  | the last charge failed; retries in progress     |
| `cancelled` | no further renewals; history kept               |

### Renewal timeline

All times in `shipping.timezone`. For a subscription renewing on day D:

1. **D - `subscriptions.reserve_days_before` (3)**: the renewal is created. Stock for
   every edition item is reserved with the same conditional update as checkout, in
   state `held` with `reserved_until` set to D at 23:59 plus
   `reservation.processing_grace_minutes`. Items excluded by the customer's allergens
   are replaced by the edition's listed alternates.
2. **D - 3, same run**: the customer gets an email with the box contents and links to
   skip this month or pause.
3. **D**: the charge is made with the stored payment method reference. On success the
   reservation commits and an order is written through `writeOrderForIntent`, so the
   warehouse sees an ordinary order.
4. **D, dispatch**: the order follows the normal dispatch rules, including
   cold-chain days. A chilled box renewing on a Thursday ships the next Monday.

Reserving three days ahead gives the shop time to substitute an out-of-stock item.
The first draft reserved on the charge day; a box item out of stock at that moment
left no time to choose an alternate.

### Substitution

If reserving an item fails at D - 3, the job tries the edition's alternates in order.
If none is available, the renewal goes to `needs_curation` and appears in the admin;
staff pick a replacement by D - 1. If nothing is chosen by D - 1 at 12:00, the box
ships without the item and the customer is credited its share of the plan price on
the next renewal.

### Charging

The stored payment method is a reference held by the payment provider; no card data
is stored here. The idempotency key for a renewal charge is
`sub_<subscriptionId>_<month>`, so a re-run of the renewal job for the same month can
never charge twice, by the same reasoning as the checkout key.

A failed charge:

- sets the subscription to `past_due` and emails the customer with a link to update
  the payment method
- retries on day 1, 3, and 5 after D
- after the third failure, releases the reservation, pauses the subscription, and
  emails the customer

The renewal's reservation is extended across the retries.

### Skip, pause, cancel

- Skip: adds the month to `skip_months`. Allowed until D - 3 at 00:00; after the
  renewal is created, skipping releases its reservation and is allowed until D - 1.
- Pause: no renewals until resumed. Resuming sets `renews_on` to the next occurrence
  of the original day.
- Cancel: takes effect after any renewal already charged. No partial refunds.

All three are available in the account area and through a signed link in the
renewal email, which works without signing in for 7 days.

### Renewal day

The day of the month of the first purchase, capped at 28, so February never skips a
renewal. A subscription started on the 30th renews on the 28th.

### Stock planning

Box editions are published by the 10th of the previous month. On publication the
admin shows the quantity needed per variant (active subscriptions times item
quantity, plus 5% for substitutions) against current stock, so purchasing can order
in time. Subscription reservations run at 02:00 so they do not compete with daytime
shop traffic for the last units.

## Alternatives considered

- **Charge first, then pick items.** Customers would be charged for boxes the shop
  cannot fill; refunds for missing items are worse than a day of substitution.
- **Let the payment provider's own subscription product handle billing.** It would
  charge on its own schedule, not tied to our stock reservation, and the renewal email
  with contents would race the charge.
- **Renewal day as any day of the month with month-end clamping.** Moves the renewal
  around in short months; capping at 28 is simpler to explain.

## Error handling

- A renewal job that crashes mid-run is resumable: renewals are created with a unique
  key on `(subscription_id, month)`, and each step checks the renewal's state before
  acting.
- A webhook for a renewal charge arrives through the same `psp-events` queue as
  checkout payments and is matched by the idempotency key prefix `sub_`.
- `needs_curation` renewals older than 24 hours raise an alert to the curation team.

## Testing (planned)

- Timeline with a fake clock across a month: renewal created at D - 3, email sent,
  charge at D, order written, reservation committed.
- Allergen exclusion replaced by an alternate; no alternate goes to
  `needs_curation`; ship-without-item credit applied on the next renewal.
- Charge failures on all three retries lead to `paused` and a released reservation.
- Renewal job run twice for one month: one renewal, one charge, one order.
- Renewal day 30 becomes 28; February renewal happens.
- Skip at D - 2 releases the reservation.

## Rollout (planned)

1. Internal plan with staff subscriptions in January 2027.
2. Public launch with the first edition published by 2027-02-10 for March boxes,
   limited to 500 subscriptions so the warehouse can learn the packing flow.
3. Raise the limit after three monthly cycles with no `needs_curation` renewal
   missing its D - 1 deadline.

## Metrics (planned)

- active subscriptions by plan and state
- renewals by outcome (`charged`, `past_due`, `paused_after_retries`)
- substitutions per edition and `needs_curation` count
- churn per month, counted from cancellations effective that month

## Packing

Boxes are packed in a batch on the morning of D, after the charge run at 00:30. The
warehouse gets a pick list per edition rather than one per order, and the packing slip
lists substitutions and allergen exclusions so the packer can check them. Chilled
boxes are packed only on cold-chain days.

## Open questions

- Whether a paused subscription should hold its price if plan prices rise.
- Whether to offer a first-box discount through a discount code or a plan price.
- How the multi-currency price lists will apply to plans; plans may stay EUR only.
- Whether `needs_curation` should block the charge when the missing item is the
  box's headline product.
- Whether the 28th cap should move renewals to the last business day instead.
