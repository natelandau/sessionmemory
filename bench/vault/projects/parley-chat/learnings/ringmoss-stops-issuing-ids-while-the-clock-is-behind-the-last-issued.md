---
title: ringmoss stops issuing ids while the clock is behind the last issued timestamp
uuid: 41ee4223-5a57-4624-b186-0cc489f4dc4b
summary: If the system clock steps backwards, ringmoss refuses to issue ids until wall time
  passes its last timestamp, sleeping in 1 ms steps; a step back of more than
  ringmoss max_backwards_ms (50) crashes the generator instead so the room fails fast.
created: '2026-02-11T11:51:58Z'
updated: '2026-02-11T11:51:58Z'
---
Issuing an id with an older timestamp than the previous one would break the rule that
ids within a room sort in send order. So `Ringmoss.next_id/1` compares
`System.os_time(:millisecond)` with the last timestamp it used:

- equal: increment the 12-bit sequence; at 4096, sleep until the next millisecond;
- behind by up to `max_backwards_ms` (default 50): sleep 1 ms at a time and retry,
  logging `ringmoss: clock moved backwards by 12ms, waiting` once;
- behind by more: raise `Ringmoss.ClockError`, which crashes the room process. The
  supervisor restarts it, and by then the clock has usually caught up.

Why not use the monotonic clock: it does not survive a restart, and ids must keep
increasing across restarts of the same node id.

NTP on the nodes is configured to slew, never step, so the backwards case is mostly
from VM live migration. Seen twice so far, 3 ms in production and 18 ms on a staging VM.

The generator state is per room process, not per node, so one room waiting does not
hold up others.

## Read when

- send latency spikes with "clock moved backwards" in the log
- a room crash with Ringmoss.ClockError
