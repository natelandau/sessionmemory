---
title: Every payment intent create sends the idempotency key chk_cartId_cartVersion
uuid: dd1e3ff7-e016-48a8-9503-3c1c49e7808d
summary: createPaymentIntent always passes Idempotency-Key chk_<cartId>_<cartVersion>, so a retry of
  the same cart state returns the existing intent instead of charging twice; any cart change bumps
  the version and yields a new key.
created: '2026-03-05T16:40:55Z'
updated: '2026-03-05T16:40:55Z'
---
On 2026-03-04, 17 customers were charged twice. The checkout called the provider,
timed out after 8 seconds, showed "Payment failed, try again", and the second click
created a second payment intent. Both were confirmed.

`psp-client` now refuses to create an intent without a key, and checkout derives the
key from the cart id and its version. Cart `crt_01HQ7Z3K8V2M` at version 7 sends
the header value `chk_crt_01HQ7Z3K8V2M_7`.

- Same cart and same `carts.version`: the provider returns the original intent, with
  status, for 24 hours. A double click, a browser retry, or our own retry are all
  safe.
- Any cart change (quantity, discount code, shipping address, merge on sign-in) bumps
  `carts.version`, so the next attempt gets a new key and a new amount. The old
  intent is cancelled by `cancelSupersededIntents` before the new one is created.

Do not use a random key per request. That is what the code did before the incident,
and it made retries indistinguishable from new purchases.

The provider rejects a reused key with a different amount with
`idempotency_mismatch`. If that appears, something changed the amount without
bumping the version.

## Read when

- touching payment intent creation
- an idempotency_mismatch error appears
