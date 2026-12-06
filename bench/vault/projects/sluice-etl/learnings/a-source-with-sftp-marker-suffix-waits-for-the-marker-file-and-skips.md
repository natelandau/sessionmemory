---
title: A source with sftp.marker_suffix waits for the marker file and skips the settle check
uuid: 83ccd06e-78f9-4193-83bb-57b01eb57464
summary: When a vendor writes prices_X.csv.gz.done after the data file, setting marker_suffix to
  .done makes ingest take the data file as soon as the marker exists, with no 120 second settle
  wait.
created: '2026-01-22T11:45:09Z'
updated: '2026-01-22T11:45:09Z'
---
```toml
[sources.vendor_prices.sftp]
host = "drop.vendor-prices.example"
inbox = "outbound/prices"
marker_suffix = ".done"
```

With `marker_suffix` set, `dropkeel` only considers `X` when `X.done` also exists. The
settle check is not run, so a file is picked up on the first poll after its marker
appears, instead of at least 120 seconds later.

The marker is removed together with the data file once the file is archived. A
marker without a data file is logged and left alone:

```
dropkeel: marker prices_20260122.csv.gz.done has no data file, ignoring
```

A data file without a marker is never taken, even after days. If a vendor stops
writing markers, its files pile up in `inbox/` with no error. The data-quality
freshness check is what notices that.

The prices vendor supports markers. The inventory vendor does not, so
`vendor_inventory` still relies on `sftp.settle_seconds`.

## Read when

- a vendor offers to write marker files
- files sit in the inbox and are never ingested
