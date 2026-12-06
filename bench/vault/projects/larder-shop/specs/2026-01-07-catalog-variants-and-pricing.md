---
title: Catalog variants and pricing
summary: Model each product with up to three option axes and one variant per combination that
  carries price, stock, and SKU, and store every amount as integer cents.
created: '2026-01-07T10:00:00Z'
updated: '2026-01-09T15:30:00Z'
status: shipped
---
# Catalog variants and pricing

Model the shop's products as a product with up to three option axes and one variant
per combination, with prices, stock, and SKUs on the variant. Store every amount as
integer cents. This is the data the storefront, cart, checkout, and the warehouse's
picking export all read.

## Goals

- One product page per thing a customer thinks of as one product (a cheese), with a
  picker for its sizes and packs, rather than one page per size.
- Prices that never drift by a cent through floating point arithmetic.
- SKUs that the warehouse can rely on for as long as stock exists under them.
- A product page that stays small: the picker's price and stock map is inlined in
  the HTML so selection needs no request.
- Supplier spreadsheets can be imported repeatedly without duplicating products.

## Non-goals

- Bundles and gift boxes. They are products whose variant lists component variants;
  their tax is in the tax spec.
- More than one currency. Prices are EUR. A later spec may add price lists.
- Per-customer prices or trade pricing.
- Product reviews and ratings.

## Design

### Tables

```
products      (id, handle, title, description_md, tax_category, published_at, deleted_at)
option_axes   (id, product_id, position, name)          -- position 1..3
option_values (id, axis_id, position, label, code)      -- code: short, uppercase
variants      (id, product_id, sku, price_cents, compare_at_cents,
               weight_grams, enabled, sku_locked_at, deleted_at)
variant_options (variant_id, option_value_id)
inventory     (variant_id, available, on_hand)
```

`handle` is the URL slug (`/p/queijo-serra`) and is unique among live products.

A product with no option axes has exactly one variant, created with it, so every
code path deals with variants only. The cart, the order, and the warehouse never
see a product without a variant.

### Limits

`catalog.max_option_axes = 3` and `catalog.max_variants = 100`. `createVariants`
computes the full cross product before writing and fails with
`VARIANT_LIMIT: product <handle> would have N variants, limit is 100`.

The reason is the product page. The picker inlines a map from option combination
to `{ variantId, priceCents, available }`. At 100 entries that map is about 9 KB.
The supplier's sardine product with 4 axes would have had 480 combinations and a
41 KB map. The import splits such a product instead.

Disabled variants count toward the limit, because their SKUs stay reserved.

### Money

Every amount is an integer number of cents in a `Money` value
`{ cents: number, currency: "EUR" }` from `packages/money`.

- Columns are `integer` and named `*_cents`.
- `Money.add`, `subtract`, and `multiply` throw `MoneyError` on a non-integer
  input: `MoneyError: non-integer amount 12.990000000000002 (expected integer minor
  units)`.
- `Money.applyRate(rate, rounding)` is the only way to multiply by a fraction and
  needs an explicit rounding mode (`"half-even"` or `"half-up"`).
- `formatMoney(m, locale)` formats for display, in views only. The API returns
  `{ cents, currency }`.

`integer` holds amounts up to 21,474,836.47 EUR, far above any order.

### Compare-at prices

`compare_at_cents` shows a struck-through "was" price. It must be greater than
`price_cents` or it is ignored when rendering; the admin warns on save. It has no
effect on totals.

### SKUs

`LRD-<HANDLE>-<CODE1>[-<CODE2>[-<CODE3>]]`, uppercase, for example
`LRD-QUEIJO-SERRA-500G`. Option codes are at most 12 characters so a SKU fits the
label printer's 40-character field; a longer generated SKU fails with
`SKU_TOO_LONG`.

`sku_locked_at` is set the first time an order line references the variant. From
then on:

- renaming the product or an option does not change the existing SKU
- editing the SKU fails with `SKU_LOCKED`
- deleting the variant is a soft delete; the SKU is never reused

`variants.sku` has a unique index across all rows, deleted or not.

### Weights

`weight_grams` is required for every enabled variant, because shipping bands by
weight. Import fails a row with no weight unless the product is digital
(gift cards), which have weight 0.

### Import

`larder-admin import <file.csv>` reads the supplier format: one row per variant with
columns `handle`, `title`, `axis1`, `value1`, ... `price`, `weight_g`, `stock`.

- `price` in the spreadsheet is a decimal string such as `4.33`. It is parsed with
  `parseCents`, which splits on the decimal separator and never goes through a
  float; `4.335` is an error, not rounded.
- Rows are grouped by `handle`. An existing handle updates the product; variants
  are matched by their option values, never by row order.
- A product over a limit is skipped and listed in the report with its count.
- The run is one transaction per product, so one bad product does not stop the
  file.

Output ends with a summary line, for example
`import: 212 products, 640 variants, 3 skipped (VARIANT_LIMIT 1, SKU_TOO_LONG 2)`.

### Product page data

`getProductPage(handle)` returns the product, its axes and values in position order,
and the variant map. Stock in the map is a badge level (`in`, `low`, `out`), not
the number: `low` when `available <= catalog.low_stock_threshold` (5). Exact
numbers on a public page invite scraping by competitors.

## Alternatives considered

- **Variants as separate products linked by a group id.** Simpler tables, but every
  listing would show each size as its own card, and the picker would need a second
  query. Rejected.
- **Free-form attributes (JSON) on variants.** Flexible, but nothing could enforce
  that every combination exists once, and facets would need a separate index of
  attribute names. Rejected for option axes with positions.
- **`numeric(10,2)` prices.** Safe in Postgres, but every value crossing into
  TypeScript becomes a string or a float. Integer cents make the safe path the easy
  one.
- **`bigint` cents.** Not needed at these amounts, and the driver returns `bigint`
  columns as strings by default.

## Error handling

| Code            | When                                             | HTTP from admin API |
| --------------- | ------------------------------------------------ | ------------------- |
| VARIANT_LIMIT   | cross product over `catalog.max_variants`        | 422                 |
| AXIS_LIMIT      | a fourth option axis                             | 422                 |
| SKU_TOO_LONG    | generated SKU over 40 characters                 | 422                 |
| SKU_LOCKED      | SKU edit after the first order                   | 409                 |
| HANDLE_TAKEN    | handle already used by a live product            | 409                 |
| PRICE_FORMAT    | import price with more than two decimals         | import report only  |

Every message names the product handle, and for variant errors the variant id.

## Testing

- `money.test.ts`: every operation with integer and non-integer inputs; `applyRate`
  with both rounding modes on exact half-cent cases; `parseCents` for `4.33`,
  `4.3`, `4`, `0.05`, `4,33` (rejected), `4.335` (rejected), and negative values.
- `variants.test.ts`: cross products of 1, 2, and 3 axes; the limit at exactly 100
  and at 101; a fourth axis; disabled variants counting toward the limit.
- `sku.test.ts`: generation, the 40-character limit, the lock after an order line,
  rename keeping old SKUs, and the unique index refusing a reused SKU after a soft
  delete.
- `import.test.ts` runs the real supplier file from January (212 products) as a
  fixture and asserts the summary line, then runs it a second time and asserts no
  new rows.
- Database tests need `LARDER_TEST_DATABASE_URL`; each file gets its own schema.

## Operational notes

- The import is safe to re-run; run it after every supplier price list and check
  the skipped lines in the report.
- Changing `catalog.low_stock_threshold` changes cached product pages only after
  they expire or are purged.
- Price changes go through the admin or the import, both of which update
  `variants.price_cents` in place. Order lines copy the price at order time, so past
  orders never change.
- A variant with `price_cents = 0` cannot be enabled. Free samples are a discount,
  not a price.

## Images

Variant images are optional; a variant without one shows the product's first image.

## Rollout

Shipped 2026-01-08 with the first seed of 212 products and 640 variants. One
product, the tinned sardine selection, was split by hand into four products by
flavour after the first import skipped it. Prices moved from the prototype's
decimal strings to cents in the same change, after a cart of three 4.33 items showed
12.990000000000002.
