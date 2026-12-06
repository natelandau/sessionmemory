---
title: A held message is visible only to its sender until a moderator releases it
uuid: 1a031934-f80f-41bd-a36f-c19304be6d24
summary: A body matching a hold pattern is stored with state held, acked to the sender with
  held set to true, and broadcast to nobody; releasing it from the moderation queue
  broadcasts it with its original id, so it lands in history at its original position.
created: '2026-06-16T14:22:03Z'
updated: '2026-06-16T14:22:03Z'
---
The three moderation actions:

| action | stored | sender sees | room sees |
| --- | --- | --- | --- |
| `mask` | yes, masked text | masked | masked |
| `hold` | yes, `state = 'held'` | as sent, marked pending | nothing |
| `reject` | no | error `moderation_rejected` | nothing |

`moderation.default_action` (default `hold`) applies to lists that do not name an
action.

A held message keeps the `ringmoss` id from when it was sent. When a moderator
releases it (`POST /api/moderation/{id}/release`), the room broadcasts the `msg`
frame with that original id. Clients insert by id, so it appears where it was sent,
possibly far above the newest message. Re-issuing a new id at release was considered
and rejected because replies quoting it already reference the original.

History queries filter `state = 'held'` out unless the reader is the sender or a
moderator.

Held messages older than `moderation.hold_expiry_h` (72) are rejected automatically
by the nightly job, and the sender gets a `moderation_expired` notice on next
connect.

## Read when

- a user says their message "disappeared"
- building the moderator queue UI
