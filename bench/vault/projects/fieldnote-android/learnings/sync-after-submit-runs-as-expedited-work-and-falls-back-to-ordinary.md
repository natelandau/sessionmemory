---
title: Sync after Submit runs as expedited work and falls back to ordinary work when the expedited quota is spent
uuid: e1c6e3eb-93de-47e3-9a25-c1e6c5736cca
summary: fieldnote-sync-now is enqueued with OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST;
  on Android 12 and later the app's expedited quota is small, and without the fallback the
  enqueue throws and the submit looks failed.
created: '2026-06-11T13:17:46Z'
updated: '2026-06-11T13:17:46Z'
---
Pressing Submit marks the record `submitted` and enqueues one-time unique work
`fieldnote-sync-now` with `ExistingWorkPolicy.KEEP`, `setExpedited(...)`, and a network
constraint. Expedited work starts within seconds even when the app goes to the
background right after.

Android limits how much expedited work an app may run, based on its standby bucket.
A crew submitting 30 short inspections in an hour used it up, and with the default
policy the 31st enqueue failed. The policy is now
`OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST`, so the sync still runs, just not
at once.

On Android 11 and lower, expedited work runs as a foreground service and needs
`getForegroundInfo()`; the worker returns a silent "Syncing survey data" notification
on channel `sync_status`. Without it the worker crashed with
`IllegalStateException: Expedited WorkRequests require a ListenableWorker to provide
an implementation for getForegroundInfoAsync()`.

`KEEP` means ten rapid submits enqueue one sync, which pushes all ten.

## Read when

- submitted records wait a long time before syncing
- crashes about getForegroundInfoAsync
