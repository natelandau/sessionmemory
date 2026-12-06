---
title: Listing pages load variant prices in one batched query, not one per product card
uuid: f4a85d26-3d22-43d4-b687-15157212fc17
summary: The product card used to call getVariantPrices per card, issuing 49 queries for a 24-card
  category page; listCategory now returns cards with a priceRange from one query joined on variants,
  and a test fails if a listing render runs more than 4 queries.
created: '2026-09-22T15:30:08Z'
updated: '2026-09-22T15:30:08Z'
---
The holiday load test showed category pages at 410 ms p95 on a cache miss. Query
logging for one render of `/c/cheese`:

- 1 query for the category and its 24 products
- 24 queries `getVariantPrices(productId)` from the card component
- 24 queries `getStockBadge(productId)` from the same component

49 queries, each a round trip of about 1.5 ms plus pool wait under load.

The card component no longer fetches anything. `listCategory` returns each product
with `priceRange: { minCents, maxCents }` and `stockBadge` computed in one query:

```sql
SELECT p.id, p.handle, p.title,
       min(v.price_cents) AS min_cents, max(v.price_cents) AS max_cents,
       bool_or(i.available > 0) AS in_stock
  FROM products p
  JOIN variants v ON v.product_id = p.id AND v.enabled
  JOIN inventory i ON i.variant_id = v.id
 WHERE p.id = ANY($1)
 GROUP BY p.id;
```

Cache-miss p95 dropped to 95 ms.

To keep it that way, `tests/http/query-budget.test.ts` renders the home page, a
category, and a search page with a counting pool and fails over 4 queries:

```
query budget exceeded: /c/cheese ran 27 queries, budget is 4
```

View components get data through props only; a component that imports a repository
fails the lint rule `larder/no-data-in-views`.

## Read when

- a listing page is slow on a cache miss
- the query budget test fails
