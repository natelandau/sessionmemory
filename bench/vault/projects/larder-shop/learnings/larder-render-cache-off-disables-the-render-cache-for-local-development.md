---
title: LARDER_RENDER_CACHE=off disables the render cache for local development
uuid: 989d42e9-eae0-45cc-bd9f-7ec6d27302b3
summary: Set LARDER_RENDER_CACHE=off to bypass stalewick entirely so template edits show on reload;
  production refuses to start with the cache off unless LARDER_ALLOW_UNCACHED=1 is also set.
created: '2026-01-21T16:12:30Z'
updated: '2026-01-21T16:12:30Z'
---
The storefront serves rendered HTML through `stalewick`, which keeps responses for
`render_cache.ttl_seconds` and then serves them stale for up to
`render_cache.stale_seconds` while it re-renders in the background. In development
that means a template edit can take two minutes to appear, which looks like the edit
did not work.

`LARDER_RENDER_CACHE=off` makes `createRenderCache()` return a pass-through that
renders every request and adds `X-Render-Cache: bypass` to the response. Any other
value, or no value, leaves the cache on. `npm run dev` sets it.

In production a missing cache would multiply database load several times over, so
start-up checks `NODE_ENV`:

```
render cache is off in production; set LARDER_ALLOW_UNCACHED=1 if this is intended
```

and exits with status 78. `LARDER_ALLOW_UNCACHED=1` exists for one-off debugging on a
single instance, never for a whole deploy.

Purging without disabling is `larder-admin cache purge --all`, which also works in
development.

## Read when

- a template or style change does not appear after reload
- the storefront exits at start with status 78
