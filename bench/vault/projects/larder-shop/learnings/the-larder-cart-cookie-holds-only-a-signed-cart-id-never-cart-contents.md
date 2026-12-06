---
title: The larder_cart cookie holds only a signed cart id, never cart contents
uuid: f4fdeebe-78f1-4817-9bcd-e2db116b863c
summary: The anonymous cart cookie larder_cart is "<cartId>.<signature>" signed with the session
  keys and lives 30 days (cart.ttl_days); lines, prices, and quantities are always read from the
  carts and cart_lines tables.
created: '2026-02-11T13:40:22Z'
updated: '2026-10-07T18:02:10Z'
---
An early prototype kept the cart as JSON in a cookie. It hit the 4096-byte cookie
limit at about 30 lines, and a stale cookie could resurrect a price the shop had
since changed.

The cookie now carries only an id:

```
larder_cart=crt_01HQ7Z3K8V2M.Xq9vR1...; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=2592000
```

- The id is the `carts.id` value, a prefixed ULID.
- The part after the dot is an HMAC over the id with the first key in
  `LARDER_SESSION_KEYS`. A cookie whose signature fails is ignored and a new empty
  cart is started; no error is shown.
- `Max-Age` comes from `cart.ttl_days` (30). The nightly `purge-carts` job deletes
  anonymous carts untouched for that long.

Every page that shows the cart reads `cart_lines` joined to current variant prices.
The cart stores the quantity and variant id, not a price, so a price change shows up
on the next page view. The price is frozen only when the order is written.

`SameSite=Lax` and not `Strict`: with `Strict` a customer arriving from a newsletter
link appeared to have an empty cart on the first page.

## Read when

- a cart seems to vanish or reset
- touching cart cookies or session signing
