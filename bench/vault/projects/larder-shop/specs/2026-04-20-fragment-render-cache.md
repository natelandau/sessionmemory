---
title: Fragment render cache with shared routes and surrogate tags
created: '2026-04-20T10:00:00Z'
updated: '2026-10-07T18:00:00Z'
status: shipped
---
# Fragment render cache with shared routes and surrogate tags

Cache server-rendered pages only when their output cannot depend on who is asking,
render personal parts of the page in the browser from a small uncached endpoint, and
purge cached pages by the data they used instead of by URL. Replaces the full-page
render cache spec of 2026-01-19.

## Goals

- No personal data or cookie in any cached response, guaranteed by the cache, not by
  convention.
- Signed-in and anonymous visitors share one cache entry per catalog page.
- A price change reaches every page that shows the product within seconds, on every
  instance.
- Repeat views under 20 ms, and a hit rate at or above the full-page cache's 86 to 88%.

## Non-goals

- A cache shared between instances. Each instance keeps its own LRU; the whole
  catalog fits in 5,000 entries.
- Caching cart, checkout, or account pages.
- Edge-side includes. The hosting in front of the storefront does not support them.

## Background

On 2026-04-13 the cheese category page was rendered for a signed-in customer and
cached. For 38 minutes 1,904 responses served that customer's first name, cart count
of 3, and refreshed `larder_sid` cookie to about 1,100 visitors. Session fingerprints
made the cookie unusable elsewhere, but the name and cookie leaked. The header had
gained server-rendered personal content on 2026-03-30 and the cache key (method,
path, query) did not account for it.

## Design

### Route cache modes

Every route declares one of:

- `cache: "shared"`: output must not read the session. Stored and served to
  everyone.
- `cache: "private"`: never stored; sends `Cache-Control: private, no-store`.

There is no default; a route without a mode fails at router construction. Catalog,
category, product, search, home, and static content routes are shared. Cart,
checkout, account, and `/api/*` are private.

### Store guard

`render_cache.store_guard` runs before every store and refuses:

- any response with a `Set-Cookie` header: log `render cache skip set-cookie path=...`
- a response for a request with a session cookie on a route not marked shared: log
  `render cache skip session path=...`
- a status other than 200 or 301. A 404 is cached for at most
  `render_cache.not_found_seconds` (15).

A skip on a route marked shared means that route started reading the session. It
fires the `RenderCacheStoredPersonal` alert.

### Personal header parts

Server rendering always emits the anonymous header: "Sign in" link, cart count
element hidden. `header-state.ts` calls `GET /api/header-state` after load and fills
`data-header-state` elements. The endpoint returns `cartCount`, `signedIn`,
`firstName`, and `csrf`, with `Cache-Control: private, no-store`.

Cart counts in that endpoint are cached per session for 5 seconds on each instance,
invalidated by a cart write on the same instance. A count can lag a write on another
instance by up to 5 seconds; the cart page always reads live.

Anything else personal on a shared page (for example "You bought this on ...") is
also filled client-side from that endpoint.

### Cache key

Method, path, and the query string after normalization:

- parameters on `render_cache.ignore_params` (`utm_*`, `fbclid`, `gclid`, `ref`) are
  removed
- remaining parameters are sorted by name
- filter URLs are canonicalized by `facetloom` and redirected before rendering, so
  only canonical forms reach the cache

### Lifetimes

`render_cache.ttl_seconds = 120` fresh plus a random 0 to 15% per entry, then stale
for up to `render_cache.stale_seconds = 600` while one background render refreshes
it. The jitter keeps instances from expiring popular pages in the same second.

On a miss with no stale copy, a request waits up to 2 seconds for an in-flight render
of the same key on the same instance instead of starting its own.

### Surrogate tags

While rendering, data access records tags on the render context:

- `getProduct(id)`: `product:<id>`
- `listCategory(id)`: `category:<id>`
- any search query: `search`
- home page carousel: `home`

`stalewick` stores the tag set with the entry. The admin's product save calls
`renderCache.purgeTags([...])` with the product and its categories. Purges are soft:
entries are marked stale and re-rendered on the next request. `--hard` deletes them.

Stock changes do not purge.

### Purge broadcast

Each instance has its own LRU, so a purge is broadcast with Postgres `NOTIFY` on
channel `render_cache_purge`. Every instance `LISTEN`s and applies purges it hears,
including its own. Postgres caps a notification payload at 8,000 bytes; the sender
splits tag lists into batches of 400 tags (at most 7,900 bytes). A bulk import of
3,000 products sends 8 notifications.

The listening connection is outside the pool. If it drops, the instance reconnects
and then marks its whole cache stale, since purges may have been missed meanwhile.

## Alternatives considered

- **Vary the key on signed-in state.** Two entries per page, but a greeting with a
  name needs one entry per customer.
- **Edge-side includes for the header.** Not supported by the hosting layer.
- **Shared network cache.** Adds a network round trip to every hit, and the
  per-instance LRU already holds the catalog.

## Error handling

- `/api/header-state` failing leaves the anonymous header in place; nothing breaks.
- A form on a shared page submitted before header-state filled its CSRF token gets a
  403 page with a button that resubmits with a fresh token.
- A failed purge broadcast is retried 3 times and then logged at error level; entries
  still expire on their own within `ttl_seconds` plus `stale_seconds`.

## Testing

- `tests/http/shared-routes.test.ts` renders every shared route with and without a
  signed-in session and fails if the HTML differs. It found the "You bought this on"
  line on the first run. It runs on every pull request touching
  `apps/storefront/src/views/`.
- Store guard: a response with `Set-Cookie` is not stored; a session request to a
  private route is not stored; a 404 expires after 15 seconds.
- Router: a route with no cache mode throws at construction.
- Tag purge: rendering a category records its product tags; purging one product's
  tag marks that category entry stale.
- Broadcast: two in-process instances sharing a test database; a purge on one is
  applied on the other within 500 ms; a dropped listen connection marks everything
  stale on reconnect.
- Key normalization: `?utm_source=a&b=1` and `?b=1` share one entry.

## Operational notes

- `larder-admin cache inspect <path>` prints the stored headers, tags, age, and
  whether a session or anonymous request rendered it.
- `X-Render-Cache: hit | stale | miss | bypass` on every response.
- After the change the LRU held about 1,700 entries instead of 4,900, mostly because
  tracking parameters no longer made separate entries.
- In the September load test, cached catalog pages served at p95 31 ms at 350
  requests per second on 6 instances.

## Memory

Each instance's LRU is bounded by entry count, not bytes. Category pages are 40 to 70
KB of HTML; 5,000 entries at the largest size would be 350 MB, inside the 1 GB
container limit with room for rendering. `larder_render_cache_bytes` reports the
current size; if it passes 600 MB, raise the container limit before raising
`max_entries`. Entries are stored gzip-compressed once at store time and served
compressed to clients that accept it, which also saves the compression cost per hit.

## Deploys

A deploy starts new instances with empty caches. To keep the database from taking
every miss at once, a new instance warms its cache before joining the load balancer:
it renders the home page, every category's first page, and the 200 most viewed
product pages from the previous day (read from `page_view_daily`), 8 at a time. Warming
takes about 40 seconds and is skipped when `LARDER_RENDER_CACHE=off`. The readiness
check reports not ready until warming finishes or 90 seconds pass.

## Rollout

The store guard shipped on 2026-04-14 at 13:40, with nothing marked shared, which
dropped the hit rate to 71%. Shared routes, header-state, tags, and the broadcast
shipped on 2026-04-15 at 14:20; the hit rate was back to 87% within the hour. Jitter
and the cold-miss wait shipped on 2026-09-23 after the holiday load test showed every
instance re-rendering the home page at once.

The CSRF token joined the header-state response on 2026-10-07, when forms on shared
pages stopped carrying a token rendered for another visitor. Deploy warming shipped with the shared routes.
