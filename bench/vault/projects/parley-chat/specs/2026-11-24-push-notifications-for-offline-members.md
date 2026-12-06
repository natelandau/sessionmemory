---
title: Push notifications for offline members
created: '2026-11-24T10:00:00Z'
updated: '2026-12-01T15:00:00Z'
status: draft
---
# Push notifications for offline members

Send a mobile push notification when a member with no connected socket gets a direct
message or is mentioned, so people do not have to keep the app open to learn that
someone is waiting on them.

## Goals

- A push within about 30 seconds of a direct message or mention to a member who is
  offline.
- No push for a message the member has already read on another device.
- At most a few pushes per hour per user, whatever the traffic.

## Non-goals

- Pushes for ordinary room messages. Unread badges cover those.
- Email digests.
- Desktop browser notifications; the web client handles those while open.

## Design (proposed)

### Devices

```sql
CREATE TABLE push_devices (
  user_id     text NOT NULL,
  device_id   text NOT NULL,
  platform    text NOT NULL CHECK (platform IN ('apns', 'fcm')),
  token       text NOT NULL,
  updated_at  timestamptz NOT NULL,
  PRIMARY KEY (user_id, device_id)
);
```

Mobile clients register with `PUT /api/push/devices/{device_id}` after every launch,
since tokens rotate. A provider response saying the token is invalid deletes the row.

### Trigger

After commit, the room process checks each mentioned user, or the other member of a
direct-message room. If the user has no socket in `{:user_sockets, user_id}`, the
room enqueues `{user_id, room_id, message_id}` with `Parley.Push.Scheduler` on the
user's home node, chosen by hashing the user id onto the ring.

The scheduler waits `push.delay_ms` (30000). Then it reads the member's
`last_read_id` for the room; if it has moved past the message, or the user has a
socket again, nothing is sent. Waiting lets a quick reconnect or a read on the
desktop cancel the push.

### Limits and grouping

- `push.max_per_user_per_hour` (20). Past it, pushes for that user are dropped until
  the hour rolls over.
- Pushes for the same room within the delay window are collapsed into one ("3 new
  messages" with the latest sender's name), with the provider's collapse key set to the room id.
- The push body holds the sender's display name and the first 120 characters of the
  message, unless the user turned off previews, in which case only "New message".

### Delivery

A small HTTP client per provider, pooled per node. APNs over HTTP/2 with a token
signed by the team key from `PARLEY_APNS_KEY`; FCM with a service account from
`PARLEY_FCM_CREDENTIALS`. Provider failures retry 3 times with backoff and then drop
the push; a push is not worth more than that.

## Open questions

- Should mentions in rooms over `fanout.relay_threshold` push at all? An `@here` in
  the 20,000-member room would enqueue 20,000 pushes.
- Where the scheduler's pending pushes live across a handoff of the user's home
  node. Losing them on deploy may be acceptable given the 30 second window.
- Whether `push.delay_ms` should be shorter for direct messages than for mentions.

## Testing (planned)

- Scheduler unit tests with an injected clock: read before delay cancels, reconnect
  cancels, hourly cap, collapse per room.
- A fake provider endpoint in tests records requests; assert body, collapse key, and
  that previews are off when the user setting says so.
