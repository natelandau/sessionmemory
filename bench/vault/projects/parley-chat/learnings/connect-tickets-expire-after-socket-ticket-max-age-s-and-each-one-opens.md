---
title: Connect tickets expire after socket.ticket_max_age_s and each one opens a single socket
uuid: ccb94b68-6deb-4c9b-832d-8611141d1ce9
summary: A websocket connects with a ticket from POST /api/tickets that is valid for 300
  seconds by default and is burned on first use; a reused or stale ticket closes the
  socket with code 4001 before any frame is read.
created: '2026-01-12T16:20:11Z'
updated: '2026-01-12T16:20:11Z'
---
Browsers cannot set an `Authorization` header on a websocket upgrade, so the client
first calls `POST /api/tickets` with its session token and gets back a short ticket:

```json
{"ticket": "tk_9f2c...", "expires_in": 300}
```

It then connects to `/socket/v1?ticket=tk_9f2c...`. `Parley.Gateway.Ticket.verify/1`
checks the HMAC, the age against `socket.ticket_max_age_s` (default 300), and records
the ticket id in the `:parley_used_tickets` ETS table until it would have expired. A
second connect with the same ticket closes with:

```
close 4001 ticket_reused
```

and an old one with `close 4001 ticket_expired`. Both happen right after the upgrade,
so the client sees an open followed by an immediate close, not an HTTP 401.

Tickets are single-use because they appear in the query string, which proxies and
load balancers log. A logged ticket is useless once its socket has opened.

The client must fetch a fresh ticket on every reconnect. Caching the ticket for the
reconnect loop was the cause of the "reconnects fail for five minutes" report.

## Read when

- a client loops on close code 4001
- changing how the web client reconnects
