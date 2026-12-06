---
title: Checkout and payment provider integration
created: '2026-02-23T09:00:00Z'
updated: '2026-11-29T15:00:00Z'
status: shipped
---
# Checkout and payment provider integration

Take a cart through address, delivery, and payment, charge it through the payment
provider (PSP) with card and wallet payments, and write the order exactly once.

## Goals

- A customer is charged at most once for one cart state, whatever they click and
  however slow the provider is.
- An order is written exactly once per successful payment, whether the webhook, the
  browser redirect, or reconciliation sees the result first.
- No card data touches our servers; the provider's hosted fields collect it.
- A slow or failing provider produces a clear "pending" state, never a false
  "failed".

## Non-goals

- Saved cards for one-click purchase. The subscription draft revisits stored payment
  methods.
- Buy now, pay later methods.
- Split payments or gift card plus card. Gift cards cover the whole order or are not
  accepted at checkout.

## Design

### Steps

1. `/checkout/address`: shipping address; sets the tax region.
2. `/checkout/delivery`: dispatch estimate and shipping lines.
3. `/checkout/pay`: summary and the provider's hosted card fields.

Entering step 1 reserves stock for every line (inventory reservations spec). The
summary on step 3 is computed by `priceCart(cart)`, which applies discounts, shipping,
and tax and returns the order total as `Money`.

### Provider client

`packages/psp-client` wraps the provider's REST API. Configuration:

- `LARDER_PSP_SECRET`: API secret, required at start.
- `LARDER_PSP_WEBHOOK_SECRET`: webhook signing secret, required at start.
- `psp.timeout_ms = 8000`: per request.
- `psp.base_url`: the provider's API, overridden in tests by `psp-fake`.

The client retries a request once on a connection reset, with the same idempotency
key. It never retries on a timeout; that is the caller's decision.

### Idempotency

Every intent creation carries an idempotency key derived from the cart:
`chk_<cartId>_<cartVersion>`. `createPaymentIntent` takes the key as a required
parameter with no default.

- Same cart, same version: the provider returns the original intent for 24 hours.
- Any cart change bumps `carts.version` and yields a new key.
  `cancelSupersededIntents(cartId, version)` cancels intents for older versions still
  awaiting confirmation before the new one is created.
- A reused key with a different amount is rejected by the provider with
  `idempotency_mismatch`, which means an amount changed without a version bump: a bug,
  logged at error level.

The admin's phone payment form derives its key from the draft order id and version
the same way.

### Outcomes

`confirmPayment` returns one of:

- `succeeded`: redirect to the confirmation page
- `declined` with the provider's reason code: show the message, allow retry
- `unknown`: on a timeout or any 5xx

On `unknown`, the page shows "Confirming your payment..." and polls
`GET /checkout/status` every 3 seconds for up to 45 seconds. The server looks up the
intent by idempotency key. After 45 seconds the page says the order is pending and
that an email will follow. The pay button stays disabled while the result is
unknown.

### Order writing

`writeOrderForIntent(intentId)` creates the order, copies line prices, commits the
stock reservations, and sends the confirmation email. `orders.payment_intent_id` has
a unique index, so a second writer gets a conflict and stops. Three paths call it:

- the webhook worker for `payment_intent.succeeded`
- the confirmation page redirect, if the intent is already succeeded
- `reconcile-intents`

Confirmation emails are sent only when `orders.confirmation_sent_at` is null, set in
the same transaction as the send is enqueued.

### Webhooks

Route `/hooks/psp`, registered with `bodyMode: "raw"` so the handler gets the exact
bytes. Header `Psp-Signature: t=<unix seconds>,v1=<hex>`; the signed message is
`<t>.<raw body>`, HMAC-SHA256 with `LARDER_PSP_WEBHOOK_SECRET`, compared with
`timingSafeEqual`.

Checks, in order:

1. signature, else `400 bad_signature`
2. `|now - t| <= psp.webhook_tolerance_seconds` (300), else `400 stale_signature`
3. `INSERT INTO psp_events_seen (event_id) ON CONFLICT DO NOTHING`
4. if inserted, enqueue `{ eventId }` on the `crateloop` queue `psp-events`
5. reply 200

The provider waits 5 seconds for a 2xx before retrying, so the handler does no other
work. The worker fetches the event by id from the provider's API, takes
`pg_advisory_xact_lock(hashtext(intentId))` so events for one intent run one at a
time, and reads the intent's current state rather than trusting the event type.

The route is the only one exempt from CSRF checks, since the signature authenticates
it.

### Reconciliation

`reconcile-intents` runs every 10 minutes. It takes checkout attempts in state
`unknown` or `submitted` older than 15 minutes and younger than
`psp.reconcile_lookback_hours` (48), fetches their intents, and:

- succeeded without an order: `writeOrderForIntent`
- failed or cancelled: marks the attempt failed and releases its reservation
- processing: leaves it

## Alternatives considered

- **Random idempotency key per request.** The original design. A user-level retry
  became a new purchase; 17 customers were charged twice on 2026-03-04. Rejected.
- **Key per cart id only.** Fails with `idempotency_mismatch` when a customer edits
  the cart after a decline.
- **Processing webhooks inline.** The original design until Black Friday 2026, when
  handler time of 6 to 9 seconds triggered provider retries before the event id was
  recorded and 212 customers got duplicate confirmation emails.
- **Lower `psp.timeout_ms`.** The provider's p99 for a confirmation with a bank
  challenge is about 5 seconds; a lower timeout only makes more unknown outcomes.

## Error handling

| Situation                       | Customer sees                       | Logged as |
| ------------------------------- | ----------------------------------- | --------- |
| decline                         | provider's message, retry allowed   | info      |
| timeout or 5xx                  | confirming spinner, then pending    | warn      |
| `idempotency_mismatch`          | generic error, retry allowed        | error     |
| reservation lost before payment | "Some items sold out", back to cart | info      |
| webhook bad or stale signature  | nothing                             | warn      |

## Testing

`psp-fake` is an in-process fake of the provider used by
`tests/http/checkout-*.test.ts`. It implements intents, confirmation, idempotency
with mismatch detection, webhooks signed with a test secret, and
`PSP_FAKE_DELAY_MS`, which delays responses while still performing the action, the
way the real provider did on 2026-03-04.

- Double-charge regression: delay 300 ms, `psp.timeout_ms` 200, pay, pay again; the
  fake holds one succeeded intent.
- Cart change between attempts cancels the first intent and creates one with the new
  amount.
- Webhook signature over a recorded event byte for byte; a re-serialized body fails.
- Webhook delivered twice within 50 ms enqueues one job.
- Refund event before succeeded event for the same intent: one order in state
  `refunded`, one confirmation email, one refund email.
- Reconciliation writes the order for a succeeded intent with no webhook delivered.

## Operational notes

- Alerts: `larder_payment_duplicate_total` increasing at all; `unknown` over 5% of
  outcomes for 15 minutes; `PspEventsBacklog` when the oldest pending `psp-events`
  job is older than 60 seconds.
- `larder-admin payments find-duplicates --since <date>` lists carts with more than one
  succeeded intent; `refund-duplicates --since <date> --confirm` refunds only those
  listed and records them in `payment_refunds` with `reason = 'duplicate_charge'`.
  Both are safe to re-run.
- `larder-admin payments failed-events` lists `psp-events` jobs that failed; failed
  jobs are kept 30 days and completed ones 14 days.
- `psp_events_seen` rows are kept 30 days, longer than the provider's 3-day retry
  window.
- Instances must run NTP: a container 6 minutes behind rejected every webhook as
  stale.

## Privacy

The order stores the provider's payment method summary (brand, last four digits,
expiry month) for display only. Our logs never include the intent's client secret;
`psp-client` redacts it from every logged request and response.

## Rollout

Shipped 2026-02-26 with webhooks, and 2026-03-06 with the idempotency, unknown
outcome, and reconciliation changes after the 2026-03-04 double charges (1,284.60 EUR,
refunded on 2026-03-05). The queued webhook handling shipped on 2026-11-28 after
Black Friday; median handler time went from about 400 ms to 14 ms.
