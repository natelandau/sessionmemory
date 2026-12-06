---
title: Raw copies in the landing bucket are keyed with a sha256 prefix so files with the same name never overwrite each other
uuid: 0777ad1c-edee-4cf1-85d7-8a202a28f6a0
summary: On the autumn clock change the inventory vendor wrote two files named for 02:30 local time,
  and the second replaced the first in the bucket; keys now end in the first 12 hex digits of the
  file's sha256.
created: '2026-10-26T12:05:39Z'
updated: '2026-10-26T12:05:39Z'
---
The landing key was `raw/<source>/<ingest date>/<file name>`. On 2026-10-25 the inventory
vendor's clock passed 02:30 local twice and it wrote
`inventory_20261025_0230.csv.gz` twice, about an hour apart. The SFTP server kept
both (the second as `..._0230(1).csv.gz`), but the vendor's cleanup renamed it back
after the first was moved to archive. Ingest copied the second file over the first
in the bucket.

Keys are now:

```
raw/vendor_inventory/2026-10-25/inventory_20261025_0230.csv.gz.3f9a01c2be77
```

The suffix is the first 12 hex digits of the sha256 that ingest already computes for
`sluice_meta.ingested_files`. Backfills list by prefix and are unaffected.

The bucket now also has versioning on, so an overwrite would keep the older object.
Keys written before 2026-10-26 have no suffix; listing code accepts both forms.

## Read when

- a raw file is missing from the landing bucket
- two vendor files share a name
