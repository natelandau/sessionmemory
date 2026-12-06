---
title: A payment provider timeout is an unknown result, so checkout polls before retrying
uuid: 6964d7b9-f9f5-42ed-9a69-7b6d01ab4f50
summary: When a call exceeds psp.timeout_ms (8000) the charge may still have gone through; checkout
  shows "Confirming your payment" and polls the intent by idempotency key for up to 45 seconds
  instead of reporting failure.
created: '2026-03-06T11:20:31Z'
updated: '2026-03-06T11:20:31Z'
---
A timeout from the provider means we do not know what happened. Treating it as a
decline is what told customers to click again during the double charge of
2026-03-04.

`confirmPayment` now maps results to three outcomes:

| Provider result              | Checkout shows                       |
| ---------------------------- | ------------------------------------ |
| succeeded                    | order confirmation                   |
| declined, with a reason code | the decline message, retry allowed   |
| timeout or 5xx               | "Confirming your payment..." spinner |

In the third case the page polls `GET /checkout/status` every 3 seconds. The server
looks up the intent with the same idempotency key. After 45 seconds with no answer
the page says the order is pending and that an email will follow, and the
`reconcile-intents` job settles it within 10 minutes.

`psp.timeout_ms` stays at 8000. Lowering it was considered and rejected: the
provider's own p99 for card confirmation with a bank challenge is around 5 seconds,
and a shorter timeout would only produce more unknowns.

The retry button is disabled while the status is unknown.

## Read when

- changing checkout error handling
- a customer reports a pending order after a slow payment
