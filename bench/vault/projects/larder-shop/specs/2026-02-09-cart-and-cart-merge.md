---
title: Cart and cart merge
created: '2026-02-09T10:00:00Z'
updated: '2026-10-07T18:30:00Z'
status: shipped
---
# Cart and cart merge

Store carts in Postgres, identify an anonymous cart with a signed cookie, and merge
an anonymous cart into the account cart on sign-in without losing either.

## Goals

- A cart survives across visits for 30 days without an account.
- Signing in never loses items from either cart.
- The cart always shows current prices; a price is frozen only when the order is
  written.
- Cart writes are safe under double clicks and parallel tabs.
- A cart cannot grow large enough to make checkout slow.

## Non-goals

- Saved-for-later lists and wishlists.
- Sharing a cart between people.
- Carts in more than one currency.
- Reserving stock while items sit in the cart. Stock is reserved at checkout start;
  see the inventory reservations spec.

## Background

The prototype kept the cart as JSON in a cookie. At about 30 lines it passed the
browser's 4096-byte cookie limit and was silently dropped, and a stale cookie could
carry a price the shop had since changed.

## Design

### Tables

```
carts      (id, account_id NULL, version, created_at, touched_at, merged_into NULL)
cart_lines (cart_id, variant_id, quantity, added_at)  -- primary key (cart_id, variant_id)
cart_notices (cart_id, kind, payload, shown_at NULL)
```

`carts.id` is a prefixed ULID such as `crt_01HQ7Z3K8V2M`. A cart has no prices; lines
hold a variant id and a quantity only.

`version` is an integer incremented by every change to the cart: a line added,
removed, or changed, a discount code applied or removed, a shipping address set, a
merge. Checkout uses it as part of the payment idempotency key, so a change always
means a new payment attempt.

### Cookie

```
larder_cart=<cartId>.<hmac>; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=2592000
```

- The HMAC is computed with the signing key from the session key list (see the
  session keys and CSRF spec); any key in the list verifies.
- A cookie that fails verification is ignored and a new cart starts when the visitor
  first adds something. No cart row is created for a visitor who never adds
  anything.
- `Max-Age` comes from `cart.ttl_days` (30), refreshed on every cart write.
- `SameSite=Lax`, not `Strict`: with `Strict`, a visitor arriving from a newsletter
  link saw an empty cart on the first page.

A signed-in customer's cart is found by `account_id`; the cookie is still set so the
cart survives sign-out on that device.

### Limits

- `cart.max_lines = 50` distinct variants. Adding a 51st returns
  `422 {"code":"CART_LINE_LIMIT","limit":50}`.
- `cart.max_quantity_per_line = 24`. A quantity above it is set to 24 and the
  response carries `"adjusted": true`.

The line limit exists because tax, shipping, and reservation all work per line; a
bot cart of 600 lines made checkout time out at the reservation step. The largest
real cart seen had 31 lines.

### Writes

All cart writes go through `CartService` and run in one transaction that locks the
cart row with `SELECT ... FOR UPDATE`, applies the change, increments `version`, and
updates `touched_at`. Two tabs adding at once are serialized; neither write is lost.

Adding a variant that is already in the cart adds to its quantity. Setting quantity
0 removes the line.

Adding a disabled or deleted variant returns `404 VARIANT_UNAVAILABLE`. A line whose
variant becomes disabled while in the cart is shown greyed out with "No longer
available" and excluded from totals; checkout refuses to start until it is removed.

### Merge on sign-in

`mergeCarts(anonymous, account)` runs inside the sign-in transaction.

1. If the account has no cart, the anonymous cart is assigned to the account.
2. Otherwise the account cart survives. For each anonymous line:
   - same variant in both: quantities are summed and capped at 24
   - only in the anonymous cart: copied
3. If the result would exceed 50 lines, anonymous lines are added newest first until
   the limit; the rest are dropped.
4. Any capped or dropped line is recorded in `cart_notices` and shown once on the
   next cart page: "Some quantities were reduced to 24, the most we can send of one
   item."
5. The anonymous cart gets `merged_into = <account cart id>`, and the cookie is
   replaced with the account cart's id.
6. The account cart's `version` is incremented.

Summing was chosen over replacing (the first behaviour, which lost a laptop cart
when the customer signed in on a phone) and over "keep the larger quantity", because
customers build the two carts on purpose on different devices.

### Reading the cart

`getCartView(cartId)` joins `cart_lines` to current variant prices and returns line
totals and a subtotal as `Money`. Discounts, shipping, and tax are added by
checkout, not by the cart. The cart page is never stored in the render cache.

The header's cart count comes from `/api/header-state`, which counts lines' total
quantity.

### Cleanup

The `crateloop` job `purge-carts` runs nightly at 03:30 and deletes anonymous carts
with `touched_at` older than `cart.ttl_days`, along with their lines and notices.
Account carts are never purged. Carts with `merged_into` set are deleted after 7
days.

## Alternatives considered

- **Cart in local storage.** No server state, but the cart would not survive a
  device change after sign-in, and checkout would have to trust client-supplied
  lines.
- **Cart in the session row.** Couples cart life to session life; a sign-out would
  empty the cart.
- **Unsigned cart id cookie.** ULIDs are hard to guess but not impossible to
  enumerate within a time window; the signature makes a forged id worthless.

## Error handling

| Code                | HTTP | Meaning                                          |
| ------------------- | ---- | ------------------------------------------------ |
| CART_LINE_LIMIT     | 422  | a 51st distinct variant                          |
| VARIANT_UNAVAILABLE | 404  | variant disabled, deleted, or unknown            |
| QUANTITY_INVALID    | 422  | quantity not an integer, or negative             |
| CART_MERGED         | 409  | a write to a cart that was merged; client reloads |

The no-JavaScript add-to-cart form redirects back with `?cart_error=<code>` and the
page renders the message.

## Testing

- Merge table in `cart-merge.test.ts`: account cart empty, disjoint lines, same
  variant under and over 24, 50-line overflow with notice, and merge into a cart that
  already has a notice.
- Concurrency: two connections add the same variant at once; the result is the sum,
  and `version` increases by two.
- Cookie: a tampered signature starts a fresh cart; a cookie signed with an older key
  in the list verifies and is re-signed with the first key on the response.
- Limits: 50 lines accepted, 51st rejected with the right body; quantity 30 stored as
  24 with `adjusted`.
- `purge-carts` with a fake clock: deletes anonymous carts at 30 days and 1 second,
  keeps account carts, deletes merged carts after 7 days.

## Operational notes

- Abandoned carts are visible in the admin's "Open carts" report, anonymous ones
  without any customer data.
- Rotating session keys must keep old keys in the list for at least `cart.ttl_days`.
  A rotation on 2026-10-06 that replaced the only key made 2,300 anonymous cart
  cookies fail verification; their carts still existed but nothing linked them to
  visitors any more, and `purge-carts` removes them on its normal 30-day schedule.
- `cart_notices` rows are kept until shown and then deleted by the cart page.

## Privacy

Anonymous carts hold no personal data: a cart id, variant ids, quantities, and
timestamps. Account carts are linked to the account and deleted with it when a
customer asks for erasure. The "Open carts" report shows account carts only by
account id; support opens the customer record separately, which is logged.

## Metrics

- `larder_cart_merges_total{result="sum|assign|capped|dropped"}` counts merges by
  outcome; capped and dropped together were under 0.5% of merges in the first month.
- `larder_cart_line_limit_total` counts `CART_LINE_LIMIT` responses. Almost all come
  from bots; a sustained rise from signed-in customers would mean the limit is too
  low.
- The share of carts that reach checkout, by device, is reported weekly.

## Rollout

Shipped 2026-02-11. The JSON cookie was read one last time on the first visit after
the deploy and converted into a stored cart, then cleared, so no prototype cart was
lost. The cookie-key section was revised on 2026-10-07 when the single session key
became a list.

Merge outcomes have been counted since 2026-02-12. The 50-line and 24-unit limits have not changed since launch.
