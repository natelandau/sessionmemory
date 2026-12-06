---
title: Facet counts are disjunctive and ignore the facet's own selection
uuid: ef908738-dc12-4a7b-8b52-2be058df4360
summary: With origin:it selected, the origin facet still shows counts for every other origin as if
  origin were unfiltered, while the other facets apply it; facetloom runs one count query per
  selected facet to do this.
created: '2026-07-15T12:30:46Z'
updated: '2026-07-15T12:30:46Z'
---
Selecting "Italy" in the origin facet used to make every other origin show 0, because
counts were computed over the already filtered results. Customers could not see that
picking Spain as well would add 31 products, so nobody combined origins.

Facets now follow the usual disjunctive rule:

- values within one facet combine with OR (`origin:it,origin:es`)
- different facets combine with AND (`origin:it` and `diet:vegan`)
- a facet's counts apply every selection except its own

`facetloom.countFacets(query, selections)` builds one count query for the
unselected facets with all filters, plus one per selected facet with that facet's
filter removed. A page with three selected facets runs four count queries, each a
`GROUP BY` over the matching product ids in a CTE. On the full catalog
(about 2,400 products) the slowest takes 9 ms.

Counts are of products, not variants: a cheese with three sizes counts once.

Zero-count values are shown greyed out, not hidden, so the facet list does not jump
around as filters change. `search.max_facets` (8) limits how many facet groups the
sidebar renders.

## Read when

- facet counts look wrong after selecting a filter
- adding a new facet
