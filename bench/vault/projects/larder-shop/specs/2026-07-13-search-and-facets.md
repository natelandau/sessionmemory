---
title: Search and facets
created: '2026-07-13T09:00:00Z'
updated: '2026-09-23T16:30:00Z'
status: shipped
---
# Search and facets

Let customers find products by typing a word and narrow any listing with filters such
as origin, diet, type, and size, using Postgres alone.

## Goals

- Results for a single word in under 100 ms at p95 on a cache miss.
- Typo tolerance for the common misspellings of product names ("chorico", "parmezan").
- Filters that combine the way shoppers expect, with counts that show what each choice
  would add.
- One URL per distinct result page, so the render cache and search engines see each
  page once.
- Crawlers cannot make listings expensive.

## Non-goals

- A separate search engine service. The catalog has about 2,400 products.
- Personalized ranking.
- Search suggestions while typing. Considered for a later version.

## Design

### Index

A generated column on `products`:

```sql
search_vector tsvector GENERATED ALWAYS AS (
  setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
  setweight(to_tsvector('simple', coalesce(search_terms, '')), 'B') ||
  setweight(to_tsvector('simple', coalesce(description_text, '')), 'C')
) STORED
```

with a GIN index. The `simple` configuration, not a language one: product names mix
Portuguese, Spanish, Italian, and English, and stemming in one language mangled the
others ("queijos" and "queijo" are handled by `search_terms`, which staff fill with
plural and alternative forms).

A trigram GIN index on `title` supports the typo fallback.

### Query

1. Parse the input into terms; `websearch_to_tsquery('simple', input)`.
2. Rank with `ts_rank_cd` and a boost for in-stock products.
3. If fewer than 3 results, run a fallback on `similarity(title, input) > 0.3` and
   append its results after the full-text ones, labelled "Similar products".

### Facets

Facets are defined in `config/facets.toml`:

```toml
[facets.origin]
label = "Origin"
source = "products.origin_code"
aliases = ["country"]

[facets.diet]
label = "Diet"
source = "product_tags[diet]"
```

Current facets: `origin`, `diet`, `type`, `size`. `search.max_facets` (8) limits how
many groups the sidebar renders. `search.max_facet_values` (20) limits the values
shown per facet, sorted by count, with "Show all" loading the rest.

`facetloom` parses filter parameters and builds the SQL.

### Filter URLs

```
/c/olive-oil?f=origin:it,origin:es,diet:vegan&sort=price-asc&page=2
```

- Values within one facet combine with OR; different facets with AND.
- `facetloom.canonicalize` lowercases, drops unknown facets and values, removes
  duplicates, and sorts by facet then value. A request in any other form gets a 301
  to the canonical URL before rendering. `page=1` is dropped.
- Aliases map old facet names to current ones, so renamed facets keep bookmarks
  working.
- More than 6 selected values returns `400 too_many_filters`.

### Counts

Counts are disjunctive: a facet's counts apply every selection except its own.
`facetloom.countFacets` runs one count query for all unselected facets with every
filter applied, plus one per selected facet with that facet's filter removed. Counts
are of products, not variants. Values with zero count are shown greyed out, not
hidden.

### Paging

`search.page_size = 24`, `search.max_page = 40`. Pages 41 and above return 404 with
`X-Robots-Tag: noindex`, so the largest offset is 936. Paging is `LIMIT/OFFSET`;
keyset paging does not fit relevance order, which has no stable key, and customers
expect page numbers.

### Listing data

Search results, category pages, and the home carousel return each product card with
`priceRange` and `inStock` from one grouped query joined to `variants` and
`inventory`. View components take props only; the lint rule
`larder/no-data-in-views` forbids repository imports in view files.

### Crawlers

- Filter links carry `rel="nofollow"`.
- `robots.txt` disallows `/search` and URLs with `?f=`.
- Canonical URLs and the page cap bound the number of distinct pages.

## Alternatives considered

- **A dedicated search engine.** Better relevance tuning, but another service to run
  and keep in sync for a catalog that Postgres searches in milliseconds.
- **Language-specific text configuration.** Broke non-Portuguese names; see Index.
- **Conjunctive counts.** The first release. Selecting Italy made every other origin
  show 0, and nobody combined origins.

## Error handling

- An empty query renders the category browser instead of an error.
- `too_many_filters` returns a 400 page with a link to clear filters.
- A facet query over 50 ms logs `facetloom: count query exceeded 50 ms` with the
  canonical URL.

## Testing

- `search.test.ts` with a fixture catalog of 300 products: ranking of title over
  description matches; in-stock boost; typo fallback for "chorico" returning chouriço
  products; fallback not triggered with 3 or more results.
- `facets.test.ts`: disjunctive counts with 0, 1, and 2 selected facets; OR within a
  facet; zero-count values present.
- `canonicalize.test.ts`: order, case, duplicates, unknown values, aliases, `page=1`
  removal.
- Paging: page 40 returns results, page 41 returns 404.
- The query budget test covers search pages: at most 4 queries for the results, plus
  the count queries, which it counts separately with a limit of 1 plus the number of
  selected facets.

## Operational notes

- The slowest count query on the full catalog was 9 ms at release. In the September
  load test 31 count queries exceeded 50 ms, all the unfiltered search "oil" with the
  `size` facet's 64 values; rendering, not counting, was the cost, which
  `max_facet_values` fixed.
- Adding a facet: add it to `config/facets.toml`, make sure its source column is
  indexed, and deploy. New facets appear after cached listings expire.
- Renaming a facet: keep the old name in `aliases`.
- `search_terms` is edited in the admin; changes update the generated column at once
  and purge the `search` tag.

## Metrics

- `larder_search_queries_total{fallback="true|false"}` counts searches and whether the
  trigram fallback ran. About 7% of searches used the fallback in the first month.
- `larder_search_zero_results_total` with the normalized query as a label, capped to
  the 200 most frequent queries per day so the label set stays bounded. The weekly
  zero-results report is the main input for `search_terms`: in the first two weeks it
  showed "anchovies" (catalog says "anchovas"), "gluten free" (tag is `gluten-free`),
  and "olive oil spray" (not stocked).
- `larder_facet_count_seconds` histogram per facet.

## Relevance tuning

Ranking weights are A 1.0, B 0.6, C 0.2, the `ts_rank_cd` defaults scaled down for
descriptions, because long descriptions mention many other products ("pairs well
with our quince paste") and pushed the wrong products up. The in-stock boost
multiplies the rank by 1.3; out-of-stock products are still listed, after in-stock
ones of similar rank, because customers search for sold-out favourites to check when
they return.

`search_terms` is the lever staff use: plurals, regional names (chouriço, chorizo),
and common misspellings. Changes are visible immediately, since the generated column
updates with the row and the save purges the `search` tag.

Synonym dictionaries in Postgres were tried and dropped: they apply to every product,
and "nata" means cream in one product and a custard tart in another.

## Accessibility

- The facet sidebar is a `form` of checkboxes that submits without JavaScript; with
  JavaScript, changes apply after 400 ms of no further clicks, and the result count is
  announced through a polite live region ("48 products").
- Greyed zero-count values remain focusable and announce "0 products" so screen
  reader users get the same information.
- The page number links have `aria-current="page"` on the current page.

## Sorting

`sort` accepts `relevance` (default for search), `featured` (default for categories,
a staff-set position), `price-asc`, `price-desc`, and `newest`. Price sorts use the
product's lowest enabled variant price, so a cheese from 5.90 for 250 g sorts by 5.90.
An unknown value falls back to the default and the canonical redirect removes it.

## Rollout

Shipped 2026-07-14. Disjunctive counts, canonical redirects, the page cap, and the
crawler measures shipped on 2026-07-15 after a crawler walking every filter
combination and page up to 900 cut the render cache hit rate from 86% to 31% and kept
database CPU at 90% for two hours. `max_facet_values` shipped on 2026-09-23.

The `newest` sort was added on 2026-08-04, when the autumn range arrived and staff
wanted new products findable. Facet definitions have not changed since launch.
