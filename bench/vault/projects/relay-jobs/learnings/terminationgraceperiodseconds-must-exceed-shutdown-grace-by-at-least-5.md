---
title: terminationGracePeriodSeconds must exceed shutdown_grace by at least 5 seconds
uuid: 1709c58d-cea4-4460-8207-63f4156e0073
summary: Kubernetes sends SIGKILL after 30 seconds by default, which landed during
  rjsched's 25s grace plus lease release; the deployment sets terminationGracePeriodSeconds
  to 40.
created: '2026-10-15T10:02:09Z'
updated: '2026-10-15T10:02:09Z'
---
With `workers.shutdown_grace = "25s"`, `rjsched` needs about 27 seconds for the grace,
the cancel wait, and expiring its leases. Kubernetes' default
`terminationGracePeriodSeconds` is 30, and the `preStop` sleep of 5 seconds (to let
the Service stop routing admin traffic) counts against that same 30. The pod was
killed at second 30, before step 5 of shutdown, and its jobs kept their leases until
the reaper found them.

`deploy/k8s/rjsched.yaml` now has:

```yaml
terminationGracePeriodSeconds: 40
```

The rule: `terminationGracePeriodSeconds >= preStop sleep + shutdown_grace + 5`.
`rjsched` cannot see the pod spec, so nothing checks this automatically; the Helm
chart computes the value from `shutdownGrace` instead of taking it as a separate
input.

The log line `shutdown: released 6 leases` at the end of a pod's log confirms a clean
exit. Its absence means the pod was killed.

## Read when

- raising shutdown_grace
- writing a deployment manifest for rjsched
