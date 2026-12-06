---
title: The capture screen keeps the draft id and page index in SavedStateHandle so process death reopens the form
uuid: 56bd6ed0-3be1-4b7b-9181-9e2c2f88c093
summary: Android kills a backgrounded app while the camera is open; CaptureViewModel stores
  draftId and pageIndex in SavedStateHandle and reloads the draft from the database on
  recreation instead of keeping field values in the bundle.
created: '2026-01-12T14:26:50Z'
updated: '2026-01-12T14:26:50Z'
---
On phones with 3 GB of RAM or less, opening the system camera from a form often kills
the Fieldnote process. When the surveyor returns, Android recreates the activity and
the ViewModel from scratch.

`CaptureViewModel` writes only two keys to its `SavedStateHandle`:

| Key | Type | Meaning |
| --- | --- | --- |
| `draftId` | `String` | the record's UUIDv7 |
| `pageIndex` | `Int` | the form page that was open |

On recreation it loads the draft from `fieldnote.db` and jumps to `pageIndex`. Field
values are never put in the bundle: a long form with free text overflowed the
saved-state limit and threw `TransactionTooLargeException` on the way out, which
crashed the app in the background with no visible error.

The pending camera result is also kept: `pendingPhotoUri` (the FileProvider URI handed
to the camera) goes in the same handle so the returning result can still be attached.

To reproduce, enable Developer options, set "Background process limit" to
"No background processes", open a form, and take a photo.

## Read when

- a form reopens empty after taking a photo
- TransactionTooLargeException in crash reports
