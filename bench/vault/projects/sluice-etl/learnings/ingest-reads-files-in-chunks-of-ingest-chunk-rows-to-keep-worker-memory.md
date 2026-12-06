---
title: Ingest reads files in chunks of ingest.chunk_rows to keep worker memory under 1 GiB
uuid: 9aa44843-136b-4d02-a4be-9b00e73ee6a6
summary: Reading a 9.3 GB inventory snapshot whole got the worker OOM-killed at its 4 GiB limit;
  ingest now parses, validates, and copies 100000 rows at a time, and peak memory dropped to
  about 610 MiB.
created: '2026-10-08T17:30:11Z'
updated: '2026-10-08T17:30:11Z'
---
```toml
[ingest]
chunk_rows = 100000
```

Ingest opens the file as a stream (gzip included), decodes it with the source's
encoding, and hands the contract validator `chunk_rows` rows at a time. Valid rows of
each chunk go to the staging table through one `COPY ... FROM STDIN`; rejected rows go
to quarantine. Nothing holds more than one chunk.

The reject threshold is checked at the end of the file, over all chunks. A file that
crosses the threshold has already copied its valid rows to staging; the held batch
simply never reaches the load stage.

Measured on the 2026-10-07 inventory file (1.1 GB gzip, 9.3 GB text, 61 million
rows):

| chunk_rows | peak RSS | time |
| --- | --- | --- |
| whole file | killed at 4 GiB | - |
| 100000 | 610 MiB | 19 min |
| 20000 | 240 MiB | 26 min |
| 500000 | 2.3 GiB | 18 min |

100000 is the smallest value without a clear slowdown.

## Read when

- an ingest pod is OOMKilled or exits with 137
- a vendor's files grow
