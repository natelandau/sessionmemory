---
title: Filter URLs are normalized so equal filters share one cache key
uuid: 37965651-d332-479c-b187-89e6ba7962bb
summary: facetloom.canonicalize sorts facet names and values and lowercases them, so
  ?f=diet:vegan,origin:it and ?f=origin:IT,diet:vegan become one URL; a non-canonical request gets a
  301 to the canonical one before rendering.
created: '2026-07-15T16:20:31Z'
updated: '2026-07-15T16:20:31Z'
---
Filters live in one query parameter:

```
/c/olive-oil?f=origin:it,origin:es,diet:vegan&sort=price-asc&page=2
```

The same selection can be written many ways: facet order, value order, case,
duplicates. Each spelling was a separate render cache entry and a separate URL for
search engines.

`facetloom.canonicalize(f)`:

- lowercases names and values
- drops unknown facets and values (a stale bookmark with a retired value still works)
- removes duplicates
- sorts by facet name, then by value

If the canonical form differs from the request, the router answers `301` to the
canonical URL before any rendering, so only canonical URLs are ever cached. `sort`
and `page` stay in their own parameters and are not reordered. `page=1` is dropped
from the canonical URL.

The filter links in the sidebar are generated already canonical, so the redirect
only happens for hand-typed or old URLs.

The facet names are short codes (`origin`, `diet`, `type`, `size`), defined in
`config/facets.toml`. Renaming one breaks bookmarks; add an alias in
`aliases = ["country"]` instead.

## Read when

- the same filtered page appears under several URLs
- renaming a facet
