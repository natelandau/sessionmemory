---
title: The payment webhook records the event id and replies before any processing
uuid: 3b90a26b-6818-4940-8343-cc79c1828616
summary: /hooks/psp verifies the signature, inserts the event id into psp_events_seen, enqueues a
  crateloop job on the psp-events queue, and returns 200 within 2 seconds; processing inline took 6
  to 9 seconds on Black Friday and the provider's retries sent duplicate confirmation emails.
created: '2026-11-28T14:20:11Z'
updated: '2026-11-28T14:20:11Z'
---
The provider waits 5 seconds for a 2xx and then retries the event. On 2026-11-27 the
handler wrote the order, committed the reservation, rendered and sent the
confirmation email, and only then inserted the event id into `psp_events_seen`. Under
Black Friday load that took 6 to 9 seconds, so retries arrived before the id was
recorded, passed the dedupe check, and ran again. 212 customers got two or three
confirmation emails. Orders themselves were not duplicated, because order creation
is keyed on the payment intent id.

The handler now does only this:

1. verify the signature and timestamp
2. `INSERT INTO psp_events_seen (event_id) ... ON CONFLICT DO NOTHING`
3. if the insert added a row, enqueue `{ eventId }` on the `psp-events` queue
4. reply `200`

A duplicate delivery hits the conflict and gets 200 with no job. The worker loads
the event from the provider's API by id rather than trusting the stored body, and
is itself idempotent per event id.

Median handler time is now 14 ms. If the queue insert fails, the handler deletes the
seen row and returns 500 so the provider retries.

## Read when

- duplicate confirmation emails go out
- adding work to webhook handling
