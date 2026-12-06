---
title: The render cache refuses any response that sets a cookie
uuid: 48586d71-1b64-44b2-b64b-29fa5864cdd8
summary: stalewick's store step drops a response with a Set-Cookie header and logs render cache
  skip set-cookie; a cached session cookie and greeting from one signed-in customer were served to
  anonymous visitors for 38 minutes on 2026-04-13.
created: '2026-04-14T14:05:33Z'
updated: '2026-04-14T14:05:33Z'
---
On 2026-04-13 the cheese category page was cached while rendered for a signed-in
customer. For 38 minutes every visitor saw "Hello, <first name>" and a cart count of
3, and received that customer's refreshed `larder_sid` cookie. Sessions are bound to
a fingerprint, so nobody could act as that customer, but the name and the cookie
leaked.

The full-page cache keyed only on method, path, and query. The page rendered
differently for signed-in visitors and set a cookie when the session was refreshed,
and nothing stopped either from being stored.

Two rules now hold in `stalewick` configuration (`render_cache.store_guard`):

- A response with any `Set-Cookie` header is never stored. The skip is logged:
  `render cache skip set-cookie path=/c/cheese`.
- A response is stored only if the request carried no session cookie, or the route
  is marked `cache: "shared"`, which means its output does not read the session.

A test renders every `cache: "shared"` route with and without a session and fails if
the HTML differs.

## Read when

- personal data appears on another visitor's page
- marking a route as cacheable
