---
title: Session keys and CSRF protection
created: '2026-10-05T09:00:00Z'
updated: '2026-10-07T19:00:00Z'
status: shipped
---
# Session keys and CSRF protection

Sign session, cart, and CSRF values with a list of keys that can be rotated without
signing anybody out, and require a CSRF token on every state-changing request from a
browser.

## Goals

- Rotating the signing key signs nobody out and empties no cart.
- Every POST, PUT, PATCH, and DELETE from a browser carries a valid token.
- Forms on cached pages work for every visitor.

## Non-goals

- Server-side session revocation lists beyond the existing sign-out.
- Changing the session cookie format.

## Design

### Keys

`LARDER_SESSION_KEYS` is a comma-separated list of base64 keys, each at least 32 bytes
decoded. Start-up fails with `LARDER_SESSION_KEYS entry 2 is 16 bytes, need at least
32` otherwise.

- The first key signs every new or refreshed `larder_sid`, `larder_cart`, and CSRF
  value.
- Every key in the list verifies.
- A value verified by a key other than the first is re-signed on the next response.

Rotation: `larder-admin keys generate`, prepend the new key, deploy; after 30 days
(the longest cookie life, `cart.ttl_days`) remove the last key.

The previous variable, `LARDER_SESSION_KEY`, is read as a one-entry list with a
warning for one release.

### CSRF

The token is an HMAC of the session id with the first key. Forms carry `_csrf`;
scripts send `X-Csrf-Token`. A missing or wrong token returns
`403 {"error":"csrf_mismatch"}`.

Forms on shared (cached) pages render an empty `_csrf`, filled by `header-state.ts`
from `/api/header-state`. A form submitted before that gets a 403 page with a
resubmit button that fetches a fresh token.

`csrfExempt` in `apps/storefront/src/security.ts` lists `/hooks/psp` only.

GET handlers never write; the lint rule `larder/no-write-in-get` enforces it.

## Testing

- A cookie signed with the second key verifies and comes back signed with the first.
- A short key fails start-up with the entry number.
- Every non-GET route without the token returns 403, generated from the route table
  so a new route is covered automatically, except `/hooks/psp`.

## Rollout

Shipped 2026-10-07, the day after a rotation of the single `LARDER_SESSION_KEY`
signed out every customer and made 2,300 anonymous cart cookies fail verification.
