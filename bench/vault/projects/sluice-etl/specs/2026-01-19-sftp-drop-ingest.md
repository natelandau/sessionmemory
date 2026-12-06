---
title: SFTP drop ingest
created: '2026-01-19T09:00:00Z'
updated: '2026-10-27T09:00:00Z'
status: shipped
---
# SFTP drop ingest

Ingest vendor files that arrive on the vendors' own SFTP servers: find files that are
complete, copy each to the landing bucket, parse it into a staging table, and clear
it from the vendor's inbox. Built on `dropkeel`, our SFTP polling library, which
the pipeline already used for one-off pulls.

## Goals

- Never parse a file the vendor is still writing.
- Keep a copy of every file received, independent of the vendor's own retention, so
  any day can be reloaded later.
- Never connect to a server whose identity changed.
- One vendor's problem (an outage, a bad file, a changed key) fails only that
  vendor's ingest stage.
- Settings per source, with defaults that suit a vendor we know nothing about.

## Non-goals

- Pushing files to vendors.
- FTP, FTPS, or other transports. Both vendors offer SFTP.
- Parsing formats other than delimited text (gzip or plain). Fixed-width and
  spreadsheet files would need their own reader.
- Detecting a file the vendor overwrites with new content under the same name after we
  ingested it. Neither vendor does that.

## Design

### Configuration

```toml
[sources.vendor_prices]
kind = "sftp"
encoding = "utf-8"

[sources.vendor_prices.sftp]
host = "drop.vendor-prices.example"
port = 22
user = "sluice"
private_key_path = "/etc/sluice/keys/vendor_prices"
inbox = "outbound/prices"
pattern = "prices_*.csv.gz"
marker_suffix = ".done"
after_ingest = "archive"
archive_dir = "archive"
```

Global defaults in `[sftp]`:

| Key | Default |
| --- | --- |
| `poll_interval` | `300` (seconds, for the hourly DAG; the nightly polls once) |
| `settle_seconds` | `120` |
| `max_file_mb` | `2048` |
| `known_hosts` | `/etc/sluice/known_hosts` |
| `connect_timeout` | `"30s"` |
| `keepalive_seconds` | `15` |

### Finding complete files

Two ways, chosen per source:

1. **Marker files.** With `marker_suffix` set, a data file is ready when
   `<name><marker_suffix>` exists. Nothing else is checked. A data file without its
   marker is never ready. A marker without a data file is logged and ignored.
2. **Settle check.** Without a marker, `dropkeel` lists the inbox, waits
   `settle_seconds`, and lists again. A file is ready when its size and mtime did not
   change and its size is above zero. A file whose mtime was already older than
   `settle_seconds` at the first listing is ready at once.

Markers are preferred: they are exact and add no wait. The settle check is for vendors
whose export tool cannot write one.

Why 120 seconds: the slowest vendor link showed write bursts with gaps of up to 38
seconds during one upload. The value needs to stay well above that.

### Per-file steps

For each ready file, in name order:

1. Refuse it if larger than `max_file_mb`, at the listing, before downloading.
2. Download to `/tmp/sluice/<run_id>/<source>/`.
3. For gzip files, read the stream to the end once (integrity pass). A truncated file
   fails here, and its local copy is deleted so a stage retry downloads it again.
4. Compute the sha256 while copying to the landing bucket at
   `raw/<source>/<ingest date>/<name>.<first 12 hex of sha256>`.
5. If `sluice_meta.ingested_files` already holds the same `(source, sha256)`, skip
   parsing and go to step 7.
6. Parse with the source's encoding and stage the rows with `COPY`.
7. Once the staging transaction commits, apply `after_ingest`:
   `archive` (rename to `<archive_dir>/YYYY/MM/<name>`, with the marker), `delete`, or
   `keep`.

An `after_ingest` failure fails the stage. The file is still on the server and would
otherwise be listed again on the next poll; with the manifest in step 5 that is now
harmless, but the failure still points at a permissions problem worth fixing.

### Landing bucket

`s3://sluice-landing` (any S3-compatible store). Lifecycle rule: delete objects 400
days after creation. Versioning is on. The vendors keep files for 30 days, so the
bucket is the only long-term copy, and backfills of SFTP sources read from it.

The sha256 suffix in the key exists because a vendor can produce two files with the
same name (two `02:30` files on the night clocks go back). Keys written before
2026-10-26 have no suffix; readers accept both.

### Connections and host keys

One SSH connection per ingest stage, reused for listings, downloads, and the
`after_ingest` step. A keepalive every `keepalive_seconds` keeps the session open
through the settle wait; the prices vendor's server closes sessions idle for 60
seconds.

Host keys are pinned. `dropkeel` reads `known_hosts` on every connect and refuses a
host whose offered key is not in the file:

```
dropkeel: host key for drop.vendor-prices.example changed
  (offered SHA256:..., pinned SHA256:...)
```

There is no option to accept an unknown key. A changed key is checked with the vendor
by phone or email before the file is updated, never trusted from the connection
itself.

Private keys are mounted from per-vendor secrets, one key per vendor, mode `0400`.

### Errors and stage outcome

| Situation | Outcome |
| --- | --- |
| no ready files | stage succeeds with `files = []`; freshness checks catch a missing day |
| connect timeout or refused | stage fails, retried by stage `retries` |
| host key changed | stage fails, no retry (it cannot succeed without a change) |
| file above `max_file_mb` | stage fails, other files of the same source are not ingested |
| truncated gzip | local copy deleted, stage fails and retries |
| decoding error | stage fails, message names file, line, and byte |

Files of one source are ingested in name order, and a failure stops the rest, so files
are never loaded out of order. For both vendors the date is in the name.

### Stage outputs

```json
{"files": [{"name": "prices_20260119.csv.gz", "sha256": "3f9a...", "rows": 412880,
            "skipped": false}],
 "staging_table": "stg.fact_vendor_prices_20260119_0200"}
```

## Testing

- `dropkeel.testing.MemoryDrop` serves an in-memory SFTP tree on a local port. It can
  write a file slowly (`slow_write(path, total_bytes, chunk, pause)`), drop the
  connection after N bytes, close idle sessions after a set time, and present a
  different host key.
- Ready-file tests, one table: marker present, marker missing, marker without data,
  file still growing, zero-byte file, file older than the settle time at the first
  listing. Settle tests use a fake clock.
- Truncated download: the connection drops after half the file; the stage fails, the
  local copy is gone, and the retry stages the whole file.
- Idle session: `MemoryDrop(idle_close_seconds=60)` with `settle_seconds = 120`. The
  stage succeeds only with the keepalive enabled.
- Host key: a changed key fails the stage with both fingerprints in the message and no
  file is listed.
- `after_ingest` table: archive renames file and marker into `archive/YYYY/MM/`;
  delete removes both; keep leaves both; an archive rename refused by the server
  fails the stage after the staging commit.
- Manifest: the same bytes under a new name are archived and not parsed.
- Size cap: a 3 MB file with `max_file_mb = 2` fails at the listing; nothing is
  downloaded.

## Rollout and history

- 2026-01-19: `vendor_prices` with the settle check.
- 2026-01-22: marker files for `vendor_prices` (the vendor writes `.done`), the
  `after_ingest` setting after the staging account could not rename into the
  archive folder, the 2048 MB cap, and keepalives after idle disconnects in the settle
  wait.
- 2026-03-18: `vendor_inventory`, settle check, `encoding = "cp1252"`,
  `after_ingest = "archive"`.
- 2026-04-13: file hash manifest (`sluice_meta.ingested_files`), shipped with row
  deduplication. Caught the prices vendor's re-upload of 31 days of files the next
  morning.
- 2026-09-15: the prices vendor replaced its server and its host key without notice.
  Ingest refused to connect as designed; the key was checked by phone and the
  `sluice-sftp-known-hosts` secret updated. The steps are in the learning on host key
  changes. No code change.

## Operational notes

- `sluice sftp ls vendor_prices` lists the inbox with each file's readiness
  (`ready`, `settling`, `no marker`, `too large`) without ingesting anything. It uses
  the same connection code, so it also reports a host key mismatch.
- `sluice ingested list --source vendor_prices --since 2026-09-01` shows the manifest;
  `sluice ingested forget` removes one entry so a file can be reloaded.
- The SFTP user on both vendor servers is limited to 2 concurrent sessions. A manual
  `sluice sftp ls` during the nightly ingest uses the second; a third session is
  refused by the server with `SSH_MSG_DISCONNECT: too many sessions`.
- `sluice sftp fingerprint vendor_prices` connects only far enough to receive the
  server's host key and prints its SHA256 fingerprint next to the pinned one. It never
  authenticates, so it is safe to run against a server whose key is in question, and it
  is the command to read out when comparing with the fingerprint a vendor sends.
