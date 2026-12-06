---
title: Background sync scheduling
summary: 'Schedule all sync through WorkManager: an expedited one-time job after Submit and
  a periodic job every half hour on any network, with photos waiting for a cheap network.'
created: '2026-06-08T09:00:00Z'
updated: '2026-06-15T11:00:00Z'
status: shipped
---
# Background sync scheduling

Run sync without the app on screen, so a record submitted and pocketed reaches the server
as soon as the phone has a network, and photos follow when the network is cheap. Uses
WorkManager for all scheduling; no long-running service, no alarms.

## Goals

- A submitted record syncs within a minute of a network being available, even if the app
  was closed right after Submit.
- Changes from other devices arrive at least every half hour while the phone has a network,
  without the app open.
- Photos never use mobile data unless the profile or the surveyor allows it.
- No sync work drains the battery of a phone that is low, and nothing runs in a way that
  Android punishes (crashes, warnings in Play vitals, standby bucket demotion).
- The surveyor can always see when the last sync succeeded and force one.

## Non-goals

- Real-time push of other devices' changes (a push notification channel). The half-hour
  backstop and app-start sync are enough for the way crews work.
- Exact timing. Android decides when deferrable work runs; the design accepts that.
- Changing the sync protocol. This spec only decides when sync runs.

## Background

Until 1.4, sync ran on app start, after Submit while the app stayed open, and from the
Sync button. Crews submit and put the phone away. Office staff saw records arrive the next
morning, when the crew opened the app again, and the "last seen" column for crews was
useless.

## Design

### Work items

| Unique name | Kind | Moves | Constraints |
| --- | --- | --- | --- |
| `fieldnote-sync-periodic` | periodic | records and fields, both ways | `CONNECTED` |
| `fieldnote-sync-now` | one-time, expedited | records and fields, both ways | `CONNECTED` |
| `fieldnote-media-upload` | one-time, chained | photo files | `UNMETERED` or `CONNECTED`, `batteryNotLow` |

All three call into the same `SyncEngine`, whose `Mutex` keeps one record sync at a time
per process. Media upload holds its own lock and can run beside a record sync.

### Periodic sync

`SyncScheduler.ensurePeriodic()` runs at app start and after sign-in. It enqueues
`fieldnote-sync-periodic` with:

- interval `sync.interval_minutes` (default 30), flex 10 minutes,
- `ExistingPeriodicWorkPolicy.UPDATE`,
- `NetworkType.CONNECTED`,
- exponential backoff starting at 30 seconds.

WorkManager silently raises intervals below 15 minutes to 15. A profile value under 15 is
logged at start (`config: sync.interval_minutes 5 raised to the platform minimum 15`) so
nobody tunes a value that cannot take effect.

`UPDATE` rather than `CANCEL_AND_REENQUEUE`: re-enqueueing resets the schedule, and with
`ensurePeriodic()` on every app start a crew that opens the app often would push the next
periodic run out indefinitely. `UPDATE` keeps the next run time when only the interval
changes.

The interval is a floor. In Doze, work waits for a maintenance window; a phone left in a
vehicle overnight was measured at 3 h 20 min between runs. In the `rare` standby bucket
the gap can reach a day. Periodic sync is a backstop, not the main path.

### Sync after Submit

Submit enqueues `fieldnote-sync-now` as unique one-time work with
`ExistingWorkPolicy.KEEP`, `setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)`,
and `CONNECTED`. With `KEEP`, ten fast submits enqueue one sync that pushes all ten.

Expedited work is not held by Doze and starts within seconds of the constraint being met.
Android limits how much expedited work an app may run per period, depending on its
standby bucket. In a test of 30 submits in an hour on Android 14, the quota ran out around
the 20th; with the fallback policy the rest ran as ordinary work within a few minutes.
Without it, enqueueing throws and the submit looks failed.

On Android 11 and lower expedited work runs as a foreground service and the worker must
implement `getForegroundInfo()`. It returns a silent, low-importance notification
"Syncing survey data" on channel `sync_status`. Missing this crashed with
`IllegalStateException: Expedited WorkRequests require a ListenableWorker to provide an implementation for getForegroundInfoAsync()`.

App start also enqueues `fieldnote-sync-now`, which replaces the old in-process start sync.

### Photos

Photos move to their own worker so that their size and network rules do not hold records
back. After each successful record sync that accepted records with pending photos, the
record worker enqueues `fieldnote-media-upload` (unique, `KEEP`):

- `UNMETERED` when `sync.wifi_only_media` is true (default), else `CONNECTED`,
- `batteryNotLow` always,
- backoff exponential from 30 seconds.

A typical record is under 4 KB and a photo about 1.1 MB, and many crews are on capped
prepaid plans, hence the default. The sync screen offers "Upload photos now using mobile
data", which enqueues the media worker once with `CONNECTED` and does not change the
setting.

Android reports some phone hotspots as unmetered. The app cannot tell; accepted.

Records therefore reach the server before their photos. The server shows such photos as
"Pending upload from device".

### Foreground service considered

Running the whole sync in a foreground service was considered and rejected. Android 14
requires a declared foreground service type and the `dataSync` type now has a time limit
per day, Play review asks for a justification, and a persistent notification for a job
that usually takes seconds is noise. Tile pack downloads keep their foreground worker;
they are long and user-initiated.

### Stale banner

After `sync.stale_banner_hours` (default 6) without a successful record sync, the form
list shows "Not synced for 6 hours" with a Sync now button. Tapping it enqueues
`fieldnote-sync-now` and shows progress in place. The banner never appears while the device
has no network at all, since crews in the field know that already; then the list shows
"Offline" in the toolbar instead.

The sync screen lists the last 20 sync attempts with time, result, records pushed and
pulled, and photos uploaded, from the `sync_log` table.

### Results and retries

Workers map sync outcomes onto WorkManager results:

| Outcome | Result |
| --- | --- |
| success | `success()` |
| network error, timeout, 5xx, `429` | `retry()`, using the work's exponential backoff |
| `409 clock_skew`, clock before a floor | `success()` after showing the clock banner; retrying cannot help until the clock changes |
| `401` after a token refresh attempt | `failure()`; sign-in is needed, the periodic work stays scheduled |
| `426 app_version_unsupported` | `failure()` and the update screen |

The backoff for `retry()` caps at 5 hours, WorkManager's maximum. Periodic work keeps its
own schedule regardless of a failed run.

A `429` from the server includes `Retry-After`; the worker records it and the next run of
any sync work waits at least that long, so a fleet of phones regaining signal at the same
time after a regional outage does not hammer the server.

### Sign-out and account changes

Signing out cancels all three unique works and clears their state. Signing in enqueues
them again through `ensurePeriodic()` and an immediate `fieldnote-sync-now`. Work never
runs for an account that is no longer signed in: each worker reads the current account at
start and exits with `success()` if there is none.

### Keys

| Key | Default | Range |
| --- | --- | --- |
| `sync.interval_minutes` | 30 | 15 to 720 |
| `sync.wifi_only_media` | true | |
| `sync.stale_banner_hours` | 6 | 1 to 72 |

### Battery

Measured on the mid-range test phone over a 10-hour field day with the defaults: sync
work used 1.8% of the battery, of which media upload over Wi-Fi at the end of the day was
1.1%. The location updates during capture dominate the app's use at about 9%. No further
battery work is planned for sync.

## Testing

- `SyncSchedulerTest` with `WorkManagerTestInitHelper` and the test driver: periodic work is
  enqueued with the right interval and policy, the minimum is logged, `UPDATE` keeps the
  schedule across repeated `ensurePeriodic()` calls, and Submit enqueues one expedited job
  for many submits.
- `MediaUploadConstraintsTest`: one table of `sync.wifi_only_media` values and manual
  overrides against expected constraints.
- `SyncWorkerForegroundInfoTest` on an API 30 emulator: an expedited run completes and
  shows the notification instead of crashing.
- Manual, per release, with the commands in the Doze learning: force idle, step to a
  maintenance window, and confirm the periodic job runs; set the standby bucket to `rare`
  and confirm Submit still syncs within a minute.
- A two-day field trial with the utility crew: compare server receive times with device
  submit times. Target: 95% of records within 5 minutes of the next network contact.

## Rollout

Ships in 1.5.0. The in-process start sync and the Sync button's direct call are removed
in the same release; both now enqueue `fieldnote-sync-now`. The office "last seen" column
starts meaning something on the day the release reaches a crew.
