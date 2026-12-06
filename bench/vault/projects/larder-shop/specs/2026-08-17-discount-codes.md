---
title: Discount codes
summary: Support percentage, fixed amount, and free base shipping codes, one per order, applied
  to eligible lines before tax, with case-insensitive lookup and a limit on failed attempts.
created: '2026-08-17T09:00:00Z'
updated: '2026-08-19T20:00:00Z'
status: shipped
---
# Discount codes

Let marketing create codes that customers enter in the cart for a percentage off, a
fixed amount off, or free base shipping.

## Goals

- Discounts that support can explain line by line on an invoice.
- Tax charged on what the customer actually pays.
- Codes that survive being printed, read aloud, and typed on a phone.
- Guessing a code is impractical.

## Non-goals

- Stacking several codes on one order.
- Automatic promotions without a code (buy two, get one).
- Customer-specific codes tied to accounts. Single-use generated codes cover the
  need.

## Design

`discount_codes (code, kind, value, starts_at, ends_at, max_uses, uses,
include_categories, exclude_categories, min_subtotal_cents)`.

- `kind = "percent"`: `value` is basis points (1000 = 10%). Each eligible line's gross
  is reduced by the percentage, rounded half-even per line, and tax is computed on the
  reduced gross.
- `kind = "amount"`: `value` is cents, spread across eligible lines in proportion to
  their gross, with the rounding remainder on the largest line.
- `kind = "shipping"`: waives the base shipping rate of the first parcel. The
  cold-chain surcharge stays.

One code per order. A second returns `409 DISCOUNT_ALREADY_APPLIED` with the applied
code, and the cart offers to replace it. Applying or removing a code bumps
`carts.version`.

Gift cards are never eligible lines.

### Entry

Codes are stored uppercase, with a unique index on `upper(code)`. Input is trimmed,
inner spaces removed, and uppercased before lookup. Generated codes are at least 6
characters from an alphabet without `0`, `O`, `1`, and `I`.

Wrong attempts are counted in `discount_attempts`: more than
`discount.max_attempts_per_hour` (10) per session, or 50 per client IP, returns
`429 DISCOUNT_RATE_LIMITED` with `retry_after_seconds`.

## Testing

- Percentage and fixed amount tables with rounding remainders on 1, 2, and 7 lines.
- Tax after discount equals tax computed on the reduced gross.
- Free-shipping code with a cold-chain line keeps the surcharge.
- Case and space variants of one code resolve to it.
- The eleventh wrong attempt in an hour returns 429; correct codes do not count.

## Rollout

Shipped 2026-08-19. The first flyer printed `Summer10` while lookup was still exact,
and about 140 customers were told the code was invalid; case-insensitive lookup and
the attempt limit shipped the same evening.
