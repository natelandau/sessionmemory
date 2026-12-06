---
title: Prices in more currencies
summary: Add GBP and CHF price lists that marketing sets, charge in the currency shown, and
  cache one page per URL and currency instead of converting at a daily rate.
created: '2026-12-01T09:00:00Z'
updated: '2026-12-02T15:30:00Z'
status: draft
---
# Prices in more currencies

Show and charge prices in GBP and CHF as well as EUR, for customers the carrier can
now reach in those countries from 2027.

## Goals

- Stable shelf prices in each currency that marketing sets, ending in .50 or .90.
- One cached page per URL and currency, not per exchange rate.
- Orders, tax, and the accounting export keep working with the currency recorded on
  every amount.

## Non-goals

- Converting at render time with a daily rate.
- Letting a customer pay in a currency other than the one shown.
- Tax rules for the new countries. A separate spec once the shipping contract is
  signed.

## Design (draft)

### Price lists

`variant_prices (variant_id, currency, price_cents)` with primary key
`(variant_id, currency)`. EUR stays in `variants.price_cents` until a later migration
moves it into the table.

`larder-admin prices suggest --currency GBP` proposes prices from a reference rate and
rounds them to the nearest .50 or .90; staff review and import them.

### Currency choice

`larder_currency` cookie, defaulting from the shipping country once known and from
the browser's language before that. The currency becomes part of the render cache key
for shared routes, so each page has at most three entries.

`Money` already carries `currency`; `Money.add` will throw on mixed currencies:
`MoneyError: cannot add GBP to EUR`.

### Thresholds

Each currency needs its own `free_threshold_cents` and `cold_chain_surcharge_cents`:
`shipping.free_threshold.GBP` and so on.

## Open questions

- A variant with no GBP price: hide it for GBP visitors, or fall back to EUR with a
  note? Hiding is simpler for checkout; falling back keeps listings complete.
- Do discount codes of kind `amount` need a value per currency, or are they EUR-only?
- How the payment provider settles non-EUR charges and which fees apply.
