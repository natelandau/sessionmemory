---
title: The boundary walking prototype records a vertex only from a fix within 10 meters accuracy, every 5 meters or 10 seconds
uuid: 4d73f97e-7b43-4d15-b022-6442e3cf2004
summary: Walking a site boundary with raw 1 Hz fixes produced zigzag polygons under trees;
  the prototype drops fixes worse than 10 m, adds a vertex after 5 m of movement or 10 s, and
  caps a boundary at 500 vertices.
created: '2026-11-11T14:28:06Z'
updated: '2026-11-11T14:28:06Z'
---
In the polygon capture prototype (`feature/boundary-walk` branch), the walk mode
listens to location at 1 second intervals and decides per fix:

1. accuracy worse than 10 m: ignored, and the status line shows "Waiting for a better
   location (18 m)",
2. less than 5 m from the last vertex and less than 10 s since it: ignored,
3. otherwise: appended as a vertex.

Raw fixes were tried first. Under a tree canopy, a 120 m boundary walked at a slow pace
came out with 340 vertices and spikes of up to 30 m, and the area was off by 22%.
With the filter the same walk gave 41 vertices and an area within 3% of the surveyed
value.

Hard limits: 500 vertices per boundary (stops recording with a message), and a closing
gap check: when the surveyor taps Finish more than 15 m from the first vertex, the app
asks whether to close the shape anyway.

The thresholds are constants in the prototype, not profile keys yet.

## Read when

- working on polygon or boundary capture
- boundaries look jagged
