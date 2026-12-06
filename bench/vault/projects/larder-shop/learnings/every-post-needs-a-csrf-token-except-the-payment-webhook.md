---
title: Every POST needs a CSRF token except the payment webhook
uuid: b20a5c81-cd2f-4029-933b-2a97677c543a
summary: The csrf middleware rejects any POST, PUT, PATCH, or DELETE without a valid _csrf field or
  X-Csrf-Token header with 403 csrf_mismatch; /hooks/psp is the only exempt route, since it is
  authenticated by its signature instead.
created: '2026-10-07T17:45:03Z'
updated: '2026-10-07T17:45:03Z'
---
The token is tied to the session: an HMAC of the session id with the current
session key. Forms carry it as a hidden field, and scripts send it as a header.

```html
<input type="hidden" name="_csrf" value="...">
```

A missing or wrong token returns:

```
403 {"error":"csrf_mismatch"}
```

Catalog pages are served from the render cache, so a token baked into their HTML
would belong to whoever rendered the page. The add-to-cart and newsletter forms on
cached pages render with an empty `_csrf` field, and `header-state.ts` fills it from
the token in `/api/header-state`. A form submitted before that script ran (very fast
click, or no JavaScript) gets a 403 page with a button that resubmits with a fresh
token.

Exempt routes are listed in `csrfExempt` in `apps/storefront/src/security.ts`. It
holds exactly one entry, `/hooks/psp`. A route that needs exemption needs another way
to authenticate the caller; adding a route there without one fails review.

GET requests never change state. A GET handler that writes fails the lint rule
`larder/no-write-in-get`.

## Read when

- a form submission returns 403 csrf_mismatch
- adding an endpoint called from outside the site
