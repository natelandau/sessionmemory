---
title: Polygon boundary capture
summary: Add a geoshape widget that records a boundary as a GeoJSON polygon, captured by walking
  it with the phone or tapping vertices on an installed tile pack, and validated before save.
created: '2026-11-09T09:00:00Z'
updated: '2026-11-12T10:00:00Z'
status: draft
---
# Polygon boundary capture

Add a `geoshape` widget so a surveyor can record a site or plot boundary as a polygon,
by walking it with the phone or by tapping vertices on the offline map. Today crews
sketch boundaries on paper and the office digitizes them weeks later.

## Goals

- A walked boundary under tree cover comes out within 5% of the surveyed area.
- Tapping vertices works offline on installed tile packs.
- The polygon is valid (closed, not self-intersecting) before it can be saved.
- A boundary merges between devices like any other field.

## Non-goals

- Lines (paths, fence runs). Possibly a later `geotrace` widget.
- Area and perimeter as separate stored fields. A schema can `calculate` them with new
  `area(${f})` and `perimeter(${f})` functions.
- Editing a single vertex after saving. The first version redraws.
- External GNSS receivers.

## Design

### Widget

`"widget": "geoshape"`, value stored as a GeoJSON `Polygon` with coordinates rounded to 7
decimal places (about 1 cm). A 500-vertex polygon stays under 20 KB, well inside the push
body budget. The whole polygon is one field, so two devices recording the same boundary
conflict as a whole and the later one wins, with the loser kept in conflicts as usual.

### Walk mode

Location at 1 second intervals. Per fix:

1. accuracy worse than 10 m: ignored, status shows "Waiting for a better location (18 m)",
2. under 5 m from the last vertex and under 10 s since it: ignored,
3. otherwise appended.

The prototype measured a 120 m loop half under trees: raw fixes gave 340 vertices and a
22% area error, the filter 41 vertices and under 3%. Smoothing rounded plot corners and
was dropped.

Pause and Resume let a surveyor step around an obstacle without recording it.

### Tap mode

Tap to add, drag to move, long-press to delete, on the map with installed packs. Snaps to
the crew's current position with a "Here" button.

### Validation

- at most 500 vertices; walk mode stops with a message at the limit,
- at Finish, a gap over 15 m to the first vertex asks whether to close,
- self-intersection refused: "The boundary crosses itself. Undo the last points or
  redraw." (sweep-line check, about 2 ms for 500 vertices),
- at least 3 distinct vertices and an area over 1 m2.

## Open questions

- Should walk thresholds be profile keys (`geoshape.min_accuracy_m`,
  `geoshape.min_spacing_m`) or schema properties per field? Wetland plots and utility
  corridors want different spacing.
- Holes (polygons with inner rings) for plots that exclude a pond. Crews asked; GeoJSON
  supports it; the UI does not yet.
- Whether the server should snap shared boundaries between adjacent sites.

## Testing

- `BoundaryFilterTest`: recorded fix sequences from the prototype walks, replayed against
  the filter, with expected vertex counts and areas.
- `PolygonValidationTest`: one table of shapes (bow-tie, open, tiny, 501 vertices).
- Field trial with the wetland crew on 10 plots with known surveyed areas.
