---
title: Capture keeps working offline for auth.offline_grace_days (14) after the refresh token expires, then locks new drafts
uuid: da25dc34-7368-46e7-a375-a37a3f2c1540
summary: A device that cannot reach the server to refresh its session may still create and edit
  drafts for 14 days past expiry; after that new drafts and Submit are locked until sign-in,
  but existing drafts stay readable and are never deleted.
created: '2026-08-12T13:20:14Z'
updated: '2026-08-12T13:20:14Z'
---
Access tokens last 1 hour and refresh tokens 30 days. A crew three weeks into a
remote survey would otherwise lose the app at day 30 with no way to sign in.

`SessionGate` checks the refresh token's expiry (stored at sign-in, so no network is
needed) against the device clock:

| State | Condition | Effect |
| --- | --- | --- |
| `active` | not expired | normal |
| `grace` | expired less than `auth.offline_grace_days` (14) ago | banner "Sign in when you have signal"; everything works, sync waits |
| `locked` | past the grace period | no new drafts, no Submit; drafts readable, photos viewable |

Locked never deletes or encrypts anything away. Signing in again as the same account
unlocks everything and syncs the backlog. Signing in as a different account is refused
while the device has unsynced records: "This phone has 37 unsynced records from
another account. Sign in as that account to sync them first."

The grace period uses the device clock, so a wrong clock can extend it. That is
accepted; the server still rejects the expired token, so no data reaches it unsigned.

## Read when

- a crew says the app locked them out in the field
- changing session or sign-in rules
