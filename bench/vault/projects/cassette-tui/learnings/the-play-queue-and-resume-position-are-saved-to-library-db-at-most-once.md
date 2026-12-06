---
title: The play queue and resume position are saved to library.db at most once a second
uuid: afe72170-2833-445b-88cf-d026790c080e
summary: The queue table and the resume position are written through a 1 s debounce, so a
  crash loses at most one second of position; cassette --no-resume starts with an empty queue.
created: '2026-11-03T09:19:01Z'
updated: '2026-11-03T09:19:01Z'
---
The play queue is the `queue` table in `library.db`, and the current track and its
position are in `resume_state`. Writing on every change made the scanner and the
queue fight for the database during big scans.

Changes now mark the queue dirty and a background task flushes at most once per
second. Position is written in whole seconds. On a clean exit the queue is flushed
immediately. After a crash, playback resumes up to a second early, which nobody minds.

`cassette --no-resume` starts with an empty queue and does not overwrite the saved
one until the queue changes. `[playback] resume = false` makes that permanent.

## Read when

- the queue is lost or out of date after restart
- adding state that must survive a restart
