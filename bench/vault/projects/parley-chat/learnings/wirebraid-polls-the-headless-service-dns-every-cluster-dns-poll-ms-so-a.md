---
title: wirebraid polls the headless service DNS every cluster.dns_poll_ms, so a new pod joins in up to 5 seconds
uuid: d4b8d2e0-e230-46bb-a609-be758e99782e
summary: Cluster membership comes from A records of cluster.dns_name polled every 5000 ms;
  a new pod connects and takes its share of rooms within one poll, and a pod that has
  disappeared from DNS is dropped only when its distribution connection also fails.
created: '2026-01-27T16:55:30Z'
updated: '2026-01-27T16:55:30Z'
---
`wirebraid` resolves `cluster.dns_name` (production:
`parley-headless.chat.svc.cluster.local`) every `cluster.dns_poll_ms` (default 5000)
and calls `Node.connect/1` for every address not yet connected. The node name is
`parley@<pod ip>`, set by `RELEASE_NODE` in `rel/env.sh.eex`.

The headless service must have `publishNotReadyAddresses: true`. Without it a pod is
not in DNS until it is ready, but readiness waits for the node to join the ring, so a
fresh cluster never formed. This cost a full afternoon.

Leaving is driven by distribution, not DNS: a node is removed from the ring on
`:nodedown`, not when its address disappears. DNS can lag by 30 seconds during a
rollout, and removing a node that is still serving rooms would start a second copy of
each of its rooms.

All nodes must share the cookie from the `parley-erlang-cookie` secret, mounted at
`RELEASE_COOKIE`.

## Read when

- a new pod does not join the cluster
- changing the headless service or node naming
