---
title: The header's cart count and account menu load from /api/header-state
uuid: fc748027-78b3-4fbe-827f-25c3d2ec55ab
summary: Pages render a neutral header with no name or cart count, and a small script fills both from
  GET /api/header-state, which is never cached; this is what lets every catalog page be one shared
  cache entry.
created: '2026-04-15T10:20:58Z'
updated: '2026-10-07T17:50:04Z'
---
After the render cache leak, the header was split into a shared part (logo, menu,
search box) and a personal part (cart count, "Hello, name", sign-in link).

Server rendering always emits the personal part in its anonymous form:

```html
<span data-header-state="cart-count" hidden>0</span>
<a data-header-state="account" href="/account/sign-in">Sign in</a>
```

`header-state.ts` calls `GET /api/header-state` after load and fills the elements.
The endpoint returns about 120 bytes:

```json
{"cartCount":3,"signedIn":true,"firstName":"Ana","csrf":"..."}
```

and sends `Cache-Control: private, no-store`.

Trade-off accepted: the cart count appears about 80 ms after first paint. Without
JavaScript the header shows "Sign in" and no count, and the cart page itself is
always rendered per request, so nothing is lost.

Do not add anything else personal to server-rendered catalog pages. Add it to the
header-state response or render that route with `cache: "private"`.

The response also carries the CSRF token, so forms on cached pages get a fresh one.

## Read when

- adding personal content to a page
- the header shows the wrong cart count
