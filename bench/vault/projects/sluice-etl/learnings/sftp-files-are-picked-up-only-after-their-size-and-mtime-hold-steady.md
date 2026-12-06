---
title: SFTP files are picked up only after their size and mtime hold steady for sftp.settle_seconds
uuid: 2da00cd4-49ac-4960-8769-5f780410e458
summary: A vendor upload that is still in progress looks like a finished file in a listing; dropkeel
  lists the inbox twice, settle_seconds (120) apart, and takes only files whose size and mtime
  did not change.
created: '2026-01-21T15:20:44Z'
updated: '2026-01-21T15:20:44Z'
---
`dropkeel.Inbox.ready_files()` works in two passes:

1. List `inbox/` and record `(name, size, mtime)` for each file.
2. Wait `sftp.settle_seconds` (default `120`).
3. List again and return only files whose size and mtime match the first pass and
   whose size is above zero.

Files that changed are left for the next poll (`sftp.poll_interval`, default `300`).

Before the rule, `vendor_prices` read `prices_20260120.csv.gz` while the vendor was
still writing it. The gzip reader failed with:

```
EOFError: Compressed file ended before the end-of-stream marker was reached
```

and the stage retried twice on the same half-written file before failing.

120 seconds is longer than the gap between write bursts seen from the slowest vendor
link (about 40 seconds). A shorter value fails again on that link.

Sources that publish a marker file do not use this rule at all; see
`sftp.marker_suffix`.

## Read when

- ingest reads a truncated or corrupt file
- adding a new SFTP vendor
