---
title: A product allows at most 3 option axes and 100 variants
uuid: a4254236-4b60-4fd8-9d17-e55169365851
summary: The catalog rejects a product with a fourth option axis or more than catalog.max_variants
  (100) combinations, failing with VARIANT_LIMIT; the admin import splits such products instead of
  raising the limit.
created: '2026-01-08T12:05:51Z'
updated: '2026-01-08T12:05:51Z'
---
A product's variants are the cross product of its option axes, for example
`size` (250g, 500g, 1kg) and `pack` (single, three-pack). Two settings bound this in
`larder.toml`:

- `catalog.max_option_axes = 3`
- `catalog.max_variants = 100`

`createVariants` in `packages/catalog` computes the cross product before writing
anything and fails with:

```
VARIANT_LIMIT: product tinned-sardines-selection would have 108 variants, limit is 100
```

The limits exist for the product page, not the database. The variant picker renders
one button group per axis and preloads a price and stock map for every combination
into the page. At 100 variants that map is about 9 KB of inline JSON; a supplier
spreadsheet with 4 axes produced 480 combinations and a 41 KB map, most of them never
stocked.

When an import hits the limit, `larder-admin import` reports the product and skips
it. The fix is to split the product (for example one product per tin flavour), not to
raise `catalog.max_variants`.

Variants that are never stocked can be disabled (`variants.enabled = false`) but
still count toward the limit, because the SKU stays reserved.

## Read when

- an import or admin edit fails with VARIANT_LIMIT
- designing a product with many options
