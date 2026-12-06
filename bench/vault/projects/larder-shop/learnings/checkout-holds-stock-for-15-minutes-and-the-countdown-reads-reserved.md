---
title: Checkout holds stock for 15 minutes and the countdown reads reserved_until
uuid: 71a7ace6-9fa7-4d2a-b064-8daa9f600cff
summary: reservation.hold_minutes is 15; the checkout page renders its countdown from the server's
  reserved_until timestamp and the client offset, never from page load time, so a reloaded page does
  not reset the clock.
created: '2026-03-18T19:45:16Z'
updated: '2026-03-18T19:45:16Z'
---
Starting checkout reserves every line for `reservation.hold_minutes` (15). The page
shows "Your items are held for 14:32".

The first countdown started at 15:00 on every page load. Reloading the page showed a
fresh 15 minutes while the server-side hold kept its original expiry, and customers
were surprised by OUT_OF_STOCK after the clock said they had time left.

The page now embeds `reserved_until` (UTC ISO string) and the server's `now`. The
client computes its own clock offset from those two and counts down to
`reserved_until`. A reload shows the true remaining time.

When the countdown reaches zero, the page calls `POST /checkout/rehold`. If stock is
still available the hold is renewed once for another 15 minutes; a second expiry
sends the customer back to the cart with "Your hold expired".

Returning to the cart page does not release the hold; it expires on its own. Holds
are per checkout session, so two tabs on one cart share one hold.

Fifteen minutes was picked from checkout timings: 95% of completed checkouts finish
within 6 minutes, and the rest are mostly bank challenges, which the processing state
covers.

## Read when

- customers report the timer is wrong
- changing the hold length
