---
title: Refresh tokens rotate on every use, so token refresh runs behind one Mutex or parallel workers sign the user out
uuid: e9234ea0-2cc7-44ae-b3b4-c600d6f906cf
summary: The survey server invalidates a refresh token once it is used and treats a reused one
  as theft, revoking the whole session; TokenStore.refresh holds a process-wide Mutex and
  rechecks expiry inside it.
created: '2026-08-12T15:08:27Z'
updated: '2026-08-12T15:08:27Z'
---
Each `POST /v2/auth/refresh` returns a new access token and a new refresh token, and
the old refresh token stops working. Presenting an already-used refresh token returns
`401 {"error": "refresh_reused"}` and revokes every token in that session.

The sync worker and the media upload worker often start in the same second after the
network comes back. Both saw an expired access token, both refreshed with the same
refresh token, and the second request signed the surveyor out. Three crews hit this in
the first week of 1.7 beta.

`TokenStore.refresh()` now:

1. takes `refreshMutex` (a `kotlinx.coroutines.sync.Mutex`, one per process),
2. rereads the stored access token and returns it if it is no longer expired, since
   another caller may have refreshed while this one waited,
3. otherwise refreshes and writes both tokens in one encrypted preferences commit.

The HTTP authenticator calls the same function. A `refresh_reused` response still
signs out, but now only for a real reuse, such as a restored backup of the token file.

## Read when

- users are signed out unexpectedly
- touching token refresh or the HTTP authenticator
