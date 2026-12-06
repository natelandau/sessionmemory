---
title: A changed SFTP host key stops ingest for that source until known_hosts is updated
uuid: cd95f2ab-1b4c-40a0-bff9-4363c257c70c
summary: dropkeel pins each vendor's host key from the file in sftp.known_hosts and refuses to
  connect when it changes, failing only that source's ingest stage; the new key must be checked
  with the vendor before it is added.
created: '2026-09-15T17:00:26Z'
updated: '2026-09-15T17:00:26Z'
---
```
ingest vendor_prices: dropkeel: host key for drop.vendor-prices.example changed
  (offered SHA256:q2V0...9xk, pinned SHA256:Lm4c...0aQ)
```

The connection is never made, so no file is read. Other sources keep running, and the
DAG continues with `ingest_vendor_prices` failed and its downstream stages
`upstream_failed`.

Host keys come from the file named by `sftp.known_hosts`, mounted from the
`sluice-sftp-known-hosts` secret at `/etc/sluice/known_hosts`. There is no "accept new
key" option, by design.

To update:

1. Get the new fingerprint from the vendor through a channel other than SFTP.
2. `ssh-keyscan -t ed25519 drop.vendor-prices.example` and compare the fingerprint.
3. Replace the line in the secret and restart nothing; the file is read on every
   connect.
4. `sluice run nightly --resume`.

Both vendors announce key rotations by email; on 2026-09-15 the prices vendor
rotated without notice after replacing its server.

## Read when

- ingest fails with host key changed
- a vendor announces a server move
