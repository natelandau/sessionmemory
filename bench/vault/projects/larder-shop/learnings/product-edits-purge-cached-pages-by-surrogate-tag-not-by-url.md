---
title: Product edits purge cached pages by surrogate tag, not by URL
uuid: ec790ad0-c08d-430a-ba80-43be1dae94fa
summary: Each cached page records tags such as product:4121 and category:17; saving a product calls
  purgeTags for its product and category tags, which clears listing and search pages that a URL
  purge would miss.
created: '2026-04-15T15:45:07Z'
updated: '2026-04-15T15:45:07Z'
---
A product shows up on its own page, on every category it belongs to, on search
results, and on the home page carousel. Purging by URL only cleared the product page,
so a price change took up to `render_cache.stale_seconds` (600) to reach listings.

Every render now collects tags while it reads data. The catalog repository adds them
automatically:

- `getProduct(id)` adds `product:<id>`
- `listCategory(id)` adds `category:<id>`
- any search query adds `search`

`stalewick` stores the tag set with the entry. The admin's save handler calls:

```ts
await renderCache.purgeTags([`product:${id}`, ...categoryIds.map((c) => `category:${c}`)]);
```

Purges are soft: entries are marked stale and re-rendered on the next request, so a
bulk price import does not cause a burst of renders. A hard purge
(`larder-admin cache purge --tag product:4121 --hard`) deletes them.

Stock changes do not purge. Stock badges on cached pages can be up to
`render_cache.ttl_seconds` (120) old; the add-to-cart step checks live stock.

## Read when

- a price change is not showing on listing pages
- adding a new data source to a cached page
