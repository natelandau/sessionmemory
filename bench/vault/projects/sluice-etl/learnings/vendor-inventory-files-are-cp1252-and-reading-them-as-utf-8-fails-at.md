---
title: vendor_inventory files are cp1252, and reading them as UTF-8 fails at byte 0x96
uuid: f0c83843-c209-40ea-b724-90ddafee2b46
summary: The inventory vendor exports Windows-1252 text; product names with an en dash fail UTF-8
  decoding, so the source sets encoding to cp1252 and ingest writes UTF-8 to staging.
created: '2026-03-19T10:10:47Z'
updated: '2026-03-19T10:10:47Z'
---
The first inventory file failed in the ingest stage:

```
UnicodeDecodeError: 'utf-8' codec can't decode byte 0x96 in position 4182: invalid start byte
```

`0x96` is the en dash in Windows-1252. The vendor's export tool writes cp1252 and
has no option to change it.

```toml
[sources.vendor_inventory]
encoding = "cp1252"
```

Ingest decodes with the configured encoding and writes UTF-8 to the staging COPY.
The default is `utf-8`.

Do not set `latin-1` instead. It decodes every byte without error, but maps `0x96`
to an invisible control character, so the names look right in a terminal and wrong
in reports.

`encoding_errors = "strict"` stays the default. A byte that is not valid even in
cp1252 (`0x81`, `0x8d`, `0x8f`, `0x90`, `0x9d`) fails the file rather than being
replaced silently.

## Read when

- ingest fails with UnicodeDecodeError
- product names show odd characters in reports
