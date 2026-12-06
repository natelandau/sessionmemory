---
title: Media uploads wait for an unmetered network while sync.wifi_only_media is true, but form data syncs on any network
uuid: ab8c1f6c-1521-4853-a1f6-660aad6d8390
summary: Record data and photos run as separate workers; fieldnote-media-upload requires
  NetworkType.UNMETERED and battery-not-low by default, so photos stay queued on mobile data
  while the record itself syncs.
created: '2026-06-11T15:55:21Z'
updated: '2026-06-11T15:55:21Z'
---
Form data is small: a typical record is under 4 KB. Photos are about 1.1 MB each and
a busy day produces 200 of them. Many crews are on capped prepaid data plans.

So there are two workers:

| Work name | Moves | Constraints |
| --- | --- | --- |
| `fieldnote-sync-periodic` / `fieldnote-sync-now` | records and field values | `CONNECTED` |
| `fieldnote-media-upload` | photo files | `UNMETERED` when `sync.wifi_only_media` is true (default), else `CONNECTED`; `batteryNotLow` always |

A record can therefore reach the server before its photos. The server shows such
photos as "Pending upload from device" and the record as complete.

The surveyor can override per session from the sync screen with "Upload photos now
using mobile data", which enqueues the media worker once with `CONNECTED`. It does not
change the profile setting.

A hotspot from another phone often reports as unmetered on Android. That is accepted:
the app cannot tell, and the crew lead decides whether to share data.

## Read when

- photos are not uploading but records are
- crews ask about mobile data use
