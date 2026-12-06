---
title: Discarded drafts go to a trash kept for retention.trash_days (7) and are then deleted with their photos
uuid: f4437428-c539-4e1d-ad9f-6a36e3c741ec
summary: Discarding a draft sets discarded_at instead of deleting it; the trash screen can
  restore it for 7 days, and the purge worker deletes it and its photo files afterwards.
created: '2026-10-07T17:02:40Z'
updated: '2026-10-07T17:02:40Z'
---
Before 1.9, Discard deleted a draft and its photos at once. Twice in September a
surveyor discarded the wrong draft from the list (the two looked alike, same site, same
day) and lost an hour of work plus photos that could not be retaken.

Now:

- Discard sets `records.discarded_at` and hides the draft from the list. A snackbar
  offers Undo for 8 seconds.
- Settings > Trash lists discarded drafts with their photos' thumbnails and a Restore
  button.
- `fieldnote-purge` deletes drafts whose `discarded_at` is older than
  `retention.trash_days` (default `7`, range `1` to `60`), then their photo files.

A discarded draft is never synced. If it had already been pushed once (a draft is
pushed when "Share drafts with my crew" is on), discarding sends a delete for it on the
next sync, and restoring it pushes it again.

Trashed photos still count against storage. The storage screen shows them as a separate
line, "Trash: 240 MB", with an Empty trash button.

## Read when

- a surveyor needs to recover a discarded draft
- storage is used by drafts nobody can see
