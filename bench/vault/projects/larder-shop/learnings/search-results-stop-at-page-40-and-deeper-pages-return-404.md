---
title: Search results stop at page 40 and deeper pages return 404
uuid: 13c233d9-0814-435f-af23-54ca53787e30
summary: search.page_size is 24 and search.max_page is 40, so offset never exceeds 936; a crawler
  walking ?page=1 to ?page=900 on filter combinations filled the render cache and drove database
  CPU to 90 percent before the cap.
created: '2026-07-15T14:10:09Z'
updated: '2026-07-15T14:10:09Z'
---
Search and category listings page with `LIMIT 24 OFFSET (page - 1) * 24`. Two settings:

```toml
[search]
page_size = 24
max_page = 40
```

A request for `?page=41` or above returns 404 with the normal "no more results"
page and `X-Robots-Tag: noindex`. 40 pages is 960 products, more than any category
holds; only an unfiltered search for a very common word like "oil" gets near it.

What prompted it: one crawler followed every filter link combination and every page
number. Each unique URL was a new cache entry, so the render cache hit rate fell from
86% to 31%, and deep `OFFSET` queries scan and discard all the rows before the
offset. Database CPU sat at 90% for two hours.

Other measures taken at the same time:

- filter links carry `rel="nofollow"`
- `robots.txt` disallows `/search` and `?f=` URLs
- a filter URL with more than 6 selected values returns 400 `too_many_filters`

Keyset paging was considered and not adopted: results are sorted by relevance score,
which has no stable key, and customers expect numbered pages.

## Read when

- a page number past 40 returns 404
- database load spikes from listing pages
