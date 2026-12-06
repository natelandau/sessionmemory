---
title: Two clusters writing to one database need distinct server.node_id_offset values or message ids collide
uuid: 52e7fd83-568b-4593-bfcd-8cf7ca087a4b
summary: The ringmoss node id is the StatefulSet ordinal plus server.node_id_offset; the
  blue and green clusters both started at ordinal 0, issued identical ids in the same
  millisecond, and failed inserts with a messages_pkey unique violation.
created: '2026-10-23T14:12:40Z'
updated: '2026-10-23T14:12:40Z'
---
`Parley.Application` computes the node id at boot:

```
node_id = PARLEY_NODE_ORDINAL + server.node_id_offset
```

`PARLEY_NODE_ORDINAL` comes from the pod name suffix (`parley-3` gives 3). Inside one
cluster that is unique. During a blue-green cutover both clusters run against the same
database, and both had a pod with ordinal 0, 1, and 2.

Two rooms on the two clusters only collide if they issue the same sequence in the
same millisecond on the same node id, so it was rare but real: 14 failed sends in one
cutover, each logged as

```
** (Postgrex.Error) ERROR 23505 (unique_violation) duplicate key value violates
unique constraint "messages_pkey"
```

and returned to the client as `store_error`.

Fix: `server.node_id_offset` is 0 in the blue values file and 512 in green. Boot
fails if the result is outside 0..1023:

```
ringmoss: node id 1027 out of range 0..1023
```

so a cluster can never have more than 512 pods per color, which is far above the 12
used.

## Read when

- a unique violation on messages_pkey
- adding a third cluster or region that shares the database
