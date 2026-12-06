---
title: Offline sign-in and token refresh
created: '2026-08-10T09:00:00Z'
updated: '2026-08-14T10:00:00Z'
status: shipped
---
# Offline sign-in and token refresh

Decide what the app does when its session expires while a crew has no signal, and make
token refresh safe now that the survey server rotates refresh tokens on every use.

## Goals

- A crew on a remote trip of up to two weeks past session expiry keeps capturing.
- No record is ever pushed under another account's token.
- Concurrent workers never sign the surveyor out by refreshing at the same time.
- A locked app never hides or deletes work on the phone.

## Non-goals

- Biometric unlock or an app PIN. Phones are managed devices with a screen lock.
- Single sign-on with the contractors' own identity providers.
- Several accounts on one phone at once.

## Design

### Tokens

Access tokens last 1 hour. Refresh tokens last 30 days and are single use:
`POST /v2/auth/refresh` returns a new pair and invalidates the old refresh token. Presenting
a used refresh token returns `401 {"error": "refresh_reused"}` and revokes the whole session,
which is how the server detects a stolen token.

Both tokens and the refresh token's expiry are stored in encrypted preferences, written in
one commit so a crash cannot leave a mismatched pair.

### Refresh

`TokenStore.refresh()` is the only code that calls the refresh endpoint. It takes a
process-wide `Mutex`, rereads the stored access token, returns it if it is no longer
expired (another caller refreshed while this one waited), and otherwise refreshes. The HTTP
authenticator and every worker go through it.

In the 1.7 beta, the sync worker and the media worker refreshed with the same token 140 ms
apart when the network came back, and the second request signed the user out. Three crews
hit it in the first week.

### Offline grace

`SessionGate` derives a state from the stored refresh expiry and the device clock, with no
network:

| State | Condition | Effect |
| --- | --- | --- |
| `active` | refresh token not expired | normal |
| `grace` | expired less than `auth.offline_grace_days` (14) ago | banner "Sign in when you have signal"; capture works, sync waits |
| `locked` | later | no new drafts, no Submit; drafts and photos stay viewable |

14 days covers the longest remote trip the office schedules (11 days) with margin. The
range is 0 to 30.

The device clock decides, so a wrong clock can stretch the grace period. Accepted: the
server rejects the expired token regardless, so nothing reaches it unsigned.

### Account changes

Signing in again as the same account unlocks everything and syncs the backlog. Signing in
as a different account is refused while unsynced records exist: "This phone has 37 unsynced
records from another account. Sign in as that account to sync them first." An office admin
can release such a phone from the server, which lets the next sign-in export the unsynced
records to a diagnostics zip and then clear them.

## Testing

- `TokenStoreTest`: 20 coroutines needing a token at once against `FakeSurveyServer` make
  exactly one refresh request.
- `SessionGateTest`: one table of expiry times and clock values against expected states.
- Manual: airplane mode, clock moved 15 and 45 days past expiry, check grace and lock.

## Rollout

Ships in 1.7.0, after the server's rotating tokens have been live since July.
