---
title: Variant SKUs are LRD-handle-option-codes and lock after the first order
uuid: ae588e55-bc96-4349-876c-fec8c7ab5ce9
summary: SKUs are generated as LRD-<HANDLE>-<OPTION CODES> in uppercase, for example
  LRD-QUEIJO-SERRA-500G; once any order line references a variant, renaming the product or
  option no longer changes the SKU and an edit fails with SKU_LOCKED.
created: '2026-01-08T14:30:09Z'
updated: '2026-01-08T14:30:09Z'
---
`skuFor(product, optionValues)` in `packages/catalog/src/sku.ts` builds the SKU from
the product handle and each option value's short code, uppercased and joined with
hyphens:

```
LRD-QUEIJO-SERRA-500G
LRD-OLIVE-OIL-GALEGA-1L-3PK
```

The warehouse's picking software and the packing slips print the SKU, so it must not
change once stock has moved under it. `variants.sku_locked_at` is set by the order
writer the first time an order line references the variant. After that:

- renaming the product handle keeps old SKUs, new variants get the new handle
- an admin edit to the SKU field fails with
  `SKU_LOCKED: variant 4121 has orders since 2026-01-08; create a new variant instead`

A SKU is unique across all variants, enabled or not, and never reused after a
variant is deleted. `variants.sku` has a unique index, and deletes are soft
(`deleted_at`), so the index keeps old values.

Codes longer than 12 characters are rejected at option creation, which keeps SKUs
under the 40-character limit of the label printer.

## Read when

- an admin edit to a SKU fails
- renaming a product or option value
