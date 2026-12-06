---
title: Library watcher hits the inotify watch limit on large libraries and falls back to polling
uuid: 0180d5e1-945c-407b-8118-9866d29e6868
summary: 'nookwatch adds one inotify watch per directory, so libraries over about 8000 folders
  fail with "watch: ENOSPC adding watch" and cassette switches to a poll every library.poll_interval_s.'
created: '2026-06-03T14:47:47Z'
updated: '2026-06-03T14:47:47Z'
---
On Linux, `nookwatch` adds one inotify watch per directory under each library root.
Distributions default `fs.inotify.max_user_watches` to 8192 on many systems, and other
programs (editors, sync clients) share that budget. A library of about 8000 album
folders ran out:

```
watch: ENOSPC adding watch for /music/Various/Compilation 2004 (inotify watch limit reached)
```

On the first `ENOSPC` the watcher drops all its watches and switches to polling: a
metadata-only rescan every `[library] poll_interval_s` seconds (default 300). The
status line shows `watch: polling`. Raising the kernel limit with
`sysctl fs.inotify.max_user_watches=524288` and restarting brings live watching back.

The fallback is per run; cassette tries inotify again at the next start.

## Read when

- new files do not appear until restart on Linux
- seeing ENOSPC in the log on a system with free disk space
