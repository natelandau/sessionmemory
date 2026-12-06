---
title: LARDER_SESSION_KEYS signs with the first key and verifies with all of them
uuid: 2a12ce0c-95da-463d-9ffa-7a1e6be86248
summary: The variable is a comma-separated list of keys; rotate by prepending a new key and deploying,
  then remove the oldest after 30 days, because removing a key at once signs everybody out and
  empties every anonymous cart.
created: '2026-10-07T15:00:39Z'
updated: '2026-10-07T15:00:39Z'
---
Session cookies (`larder_sid`), cart cookies (`larder_cart`), and CSRF tokens are
all HMAC-signed with keys from:

```
LARDER_SESSION_KEYS=k3_base64...,k2_base64...,k1_base64...
```

- The first key signs every new or refreshed cookie.
- Every key in the list verifies.
- Each key must decode to at least 32 bytes; start-up fails with
  `LARDER_SESSION_KEYS entry 2 is 16 bytes, need at least 32`.

Rotation:

1. Generate a key with `larder-admin keys generate`.
2. Prepend it to the list and deploy. New cookies use it; old ones still verify.
3. After 30 days (the longest cookie life, `cart.ttl_days`), drop the last key.

The first rotation replaced the single key in one step. Every signed-in customer was
signed out, and every anonymous cart cookie failed verification, so 2,300 carts
looked empty until the customers added items again. The old carts were still in the
database; `larder-admin carts reattach` was not possible because the cookie was the
only link.

A cookie verified by a key other than the first is re-signed on its next response,
so active visitors move to the new key without noticing.

## Read when

- rotating secrets
- customers report being signed out after a deploy
