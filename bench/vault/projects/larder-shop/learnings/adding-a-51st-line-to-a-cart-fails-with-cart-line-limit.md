---
title: Adding a 51st line to a cart fails with CART_LINE_LIMIT
uuid: 68bcd10e-6880-47b0-9d98-50b78cab9b0d
summary: A cart holds at most cart.max_lines (50) distinct variants; POST /cart/lines beyond that
  returns 422 with code CART_LINE_LIMIT and the add-to-cart button shows a message instead of
  silently dropping the item.
created: '2026-02-11T15:55:38Z'
updated: '2026-02-11T15:55:38Z'
---
Two separate cart limits exist and are easy to confuse:

- `cart.max_lines = 50`: distinct variants in one cart.
- `cart.max_quantity_per_line = 24`: units of one variant.

Adding a new variant to a cart that already has 50 lines returns:

```
HTTP/1.1 422 Unprocessable Entity
{"code":"CART_LINE_LIMIT","message":"A cart can hold 50 different items.","limit":50}
```

Raising the quantity of an existing line past 24 does not fail: the quantity is set
to 24 and the response carries `"adjusted": true`, which the quantity stepper uses to
show "24 is the most we can send".

The line limit protects checkout, not storage. Tax, shipping, and reservation each
run per line, and a bot that filled carts with 600 lines made checkout time out on
the reservation step. 50 is well above the largest real cart seen (31 lines, a
restaurant restocking).

The add-to-cart form on product pages posts without JavaScript too; the no-script
path redirects back with `?cart_error=CART_LINE_LIMIT` and the page renders the same
message.

## Read when

- add to cart fails for a large cart
- changing cart limits or the add-to-cart response
