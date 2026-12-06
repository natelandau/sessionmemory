---
title: Repeat-group rows merge by row id, so rows two devices add to the same record are both kept
uuid: 2a343d0e-b797-44f0-a3f9-e6f2393b4039
summary: A repeat group (for example one row per tree in a plot) stores each row under its own
  UUIDv7 in the field path; adds never conflict, and a deleted row is a tombstone with its
  own timestamp.
created: '2026-04-09T11:34:58Z'
updated: '2026-04-09T11:34:58Z'
---
A repeat group's rows are addressed by a row id, not an index:

```
trees[0196a3c4-...]/species
trees[0196a3c4-...]/dbh_cm
```

Two surveyors adding trees to the same plot offline produce rows with different ids,
so the merge keeps both. Under index paths (`trees[3]/species`) the second device's
third tree overwrote the first device's third tree; that was the original design and
it lost rows in the first merge test.

Deleting a row writes `trees[<id>]/_deleted = true` with a fresh timestamp. A later
edit to a field of that row on another device does not bring it back unless its
timestamp is newer than the delete; then the row reappears with a "Restored by a
newer edit" note.

Row order on screen is the row id's time order, which is creation order on each
device. Manual reordering is not supported; the schema can sort by a field instead
with `"order_by": "tag_number"`.

## Read when

- rows go missing or duplicate in repeat groups after sync
- adding reorder support
