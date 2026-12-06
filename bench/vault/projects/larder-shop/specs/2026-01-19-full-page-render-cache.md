---
title: Full-page render cache
summary: Cache whole rendered GET pages in each storefront process with stalewick, keyed by
  path and query, fresh for two minutes and then served stale while one request renders a
  new copy.
created: '2026-01-19T09:30:00Z'
updated: '2026-04-20T10:00:00Z'
status: superseded
superseded_by: 2026-04-20-fragment-render-cache.md
---
# Full-page render cache

Cache whole server-rendered HTML pages in each storefront instance with `stalewick`,
so repeat views of catalog pages do not render or query the database.

## Goals

- Repeat views of a category or product page served in under 20 ms.
- A price change visible on the product page within 2 minutes.
- No extra infrastructure: the cache lives in the storefront process.

## Non-goals

- Caching account, cart, or checkout pages. They send `Cache-Control: private` and
  are skipped.
- A cache shared between instances.

## Design

- Key: HTTP method, path, and raw query string.
- Only `GET` and `HEAD` requests with a 200 response are stored, with their headers.
- `render_cache.ttl_seconds = 120` fresh, then served stale for up to
  `render_cache.stale_seconds = 600` while one background render refreshes it
  (single-flight per key per instance).
- In-memory LRU, `render_cache.max_entries = 5000`.
- Response header `X-Render-Cache: hit | stale | miss`.
- The admin purges the product page URL on save; `larder-admin cache purge --all`
  clears everything.
- `LARDER_RENDER_CACHE=off` disables the cache for development. Production refuses
  to start with it off unless `LARDER_ALLOW_UNCACHED=1`.

Catalog pages are assumed to be the same for every visitor, because the header shows
only a cart icon with no count.

## Testing

- Hit, stale, and miss paths with a fake clock.
- Single-flight: 20 concurrent stale requests start one render.
- Non-200 responses and `private` routes are never stored.

## Status

Superseded by the fragment render cache spec of 2026-04-20. The assumption that
catalog pages are the same for everybody stopped holding when the header gained a
cart count and greeting on 2026-03-30, and on 2026-04-13 a signed-in customer's
greeting and session cookie were cached and served to anonymous visitors for 38
minutes. The key also had no notion of tags, so listing pages showed old prices for up
to 10 minutes after a change.
