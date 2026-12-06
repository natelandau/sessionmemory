---
title: Tax calculation
summary: Compute the tax inside each tax-inclusive order line and shipping line with half-even
  rounding, with rates and regions in a configuration file, so totals match the accounting
  system's invoices to the cent.
created: '2026-05-11T09:00:00Z'
updated: '2026-11-29T15:45:00Z'
status: shipped
---
# Tax calculation

Compute the tax inside every order line and shipping line so that our totals match
the invoices the accounting system produces to the cent, with rates and regions kept
in configuration rather than code.

## Goals

- Every order's tax total equals the accounting system's invoice, cent for cent.
- Rates, regions, and shipping rules change by editing a file and deploying, without
  code changes.
- Bundles get the right category without staff picking one by hand.
- An address the tables do not cover fails checkout clearly instead of charging a
  guessed rate.

## Non-goals

- Tax on sales outside Portugal. The shop ships to the mainland, the Azores, and
  Madeira only.
- Tax-exclusive prices for business customers.
- Filing or reporting. The accounting system does that from the exported orders.

## Background

The first tax module summed line gross amounts per rate over the whole order and
rounded once. The April reconciliation found 214 orders where that total differed
from the accounting system's invoice by 1 or 2 cents, because the accounting system
rounds per line. The shipping line was also always taxed at the standard rate, and
the "Breakfast crate", a gift box with a ceramic jam pot, had been sold at the
reduced food rate since January because staff picked the category.

## Design

### Prices include tax

Prices on the shop are tax-inclusive, as customers expect. The tax inside a line is

```
lineTax = round_half_even(lineGross * rate / (1 + rate))
```

computed with `Money.applyRate`. The division runs on integers and a rational rate
(`23/100`), so an exact half cent is detected exactly. Order tax is the sum of line
taxes plus shipping tax.

### Rounding

`tax.rounding`:

- `"line"` (default): round each line, then sum. Matches the accounting system.
- `"invoice"`: sum unrounded per rate, round once. Kept for a possible change of
  accounting system; not used.

Half-even because the accounting system uses it, and because half-up adds one cent
per line whose exact tax ends in half a cent.

### Rate categories

Each product has `tax_category`:

- `food_reduced`: most groceries
- `standard`: kitchenware, textiles, and other non-food items
- `zero`: printed recipe cards and similar zero-rated items

Gift cards are not a taxable sale; tax applies when they are redeemed against goods.
They carry the category `none` and are excluded from tax calculation.

### Bundles

A bundle's category is computed from its components with
`tax.mixed_box_rule = "highest"`:

- all components `food_reduced`: `food_reduced`
- any `standard` component: the whole bundle is `standard`
- `zero` components are ignored

The admin shows the computed category read-only with the component that decided it,
for example `standard (because of: Jam pot, glazed, VAR-8812)`. Changing a component
recomputes the category in the same transaction and purges the bundle's cached pages.

Splitting a bundle price across components by value was rejected: the shop sets one
bundle price and has no per-component prices to split by.

### Regions

`tax/regions.toml`, loaded at start from `LARDER_TAX_TABLE_PATH` (default
`config/tax/regions.toml`):

```toml
[regions.PT-mainland]
standard = 0.23
food_reduced = 0.06
tax_shipping = true
shipping_rate = "dominant"
```

with entries for `PT-azores` and `PT-madeira`. The region comes from the shipping
address's postcode through `tax/postcodes.csv` (prefix ranges to region). The
billing address is never used.

A postcode with no range fails checkout at the address step:

```
TAX_REGION_UNKNOWN: no tax region for country PT postcode 9980-000
```

### Shipping tax

- `tax_shipping = false`: shipping lines carry no tax.
- `shipping_rate = "dominant"`: shipping takes the highest rate among the goods in
  the order. A box of only preserves taxes shipping at the reduced rate; add a knife
  and shipping is taxed at the standard rate.
- `shipping_rate = "standard"`: always standard.

The cold-chain surcharge is a shipping line and follows the same rule.

### Discounts

Discounts reduce line gross before tax: a percentage code reduces each eligible line
and tax is computed on the reduced gross. See the discount codes spec.

### Order record

`order_lines` store `gross_cents`, `tax_cents`, `tax_rate` (as a string such as
`"0.06"`), and `tax_category` at order time. The accounting export reads these
columns and never recomputes. A later rate change never alters a past order.

## Alternatives considered

- **Tax-exclusive storage with tax added at display.** Prices would show odd cents
  (5.29 + 6% = 5.6074); the shop wants round shelf prices.
- **An external tax calculation service.** Overkill for one country with three
  regions, and a network call in every cart view.
- **Staff-chosen bundle categories.** What existed; it was wrong for four months on
  one product.

## Error handling

- `TAX_REGION_UNKNOWN` at checkout: message asks the customer to check the postcode
  and offers support contact. Logged at error level, since it means the postcode
  table has a gap.
- A missing rate for a category in a region fails start-up:
  `tax table: region PT-madeira has no rate for food_reduced`.
- A product with category `none` that is not a gift card fails validation on save.

## Testing

- `tax-rounding.test.ts` holds the 214 reconciliation orders as fixtures with the
  accounting system's numbers as expected values. All match under `"line"`.
- Exact half-cent cases for half-even on both rates.
- Bundle category table: all food, one standard component, zero components only,
  mixed zero and food.
- Shipping tax: `tax_shipping` false; dominant with food only; dominant with one
  standard line; standard mode.
- `postcodes.test.ts` asserts that every postcode range in the carrier's zone file
  maps to a region. It started with the May zone file and was extended to the
  November zone file.

## Operational notes

- Rate changes: edit `regions.toml`, deploy. Rates are read once at start. Cached
  product pages show prices, which are tax-inclusive and unchanged by a rate change;
  only the tax split on invoices changes.
- The monthly reconciliation against the accounting system should report zero
  differences. Any difference is a bug to investigate, never to round away.
- The postcode table gaps found so far: 9980 (Azores, found in May) and 9385
  (Madeira, found on Black Friday). Both were missing from the first table, which was
  built from a list of mainland postcodes plus islands by hand. When the carrier
  publishes a new zone file, run the postcode test against it.

## Accounting export

The nightly `export-orders` job writes one CSV per day for the accounting system with
one row per order line and one per shipping line:

```
order_id,line_type,sku,gross_cents,tax_cents,tax_rate,tax_category,region
```

`line_type` is `goods`, `shipping`, or `surcharge`. Gift card sales appear with
`tax_category = none` and `tax_cents = 0`; their redemption appears as a negative
`payment` line. The accounting system imports the file at 06:00 and reports
differences the same morning.

The export never recomputes tax. If a stored line is wrong, it is corrected with a
credit note order in the admin, never by editing the order line, so the export and the
invoice already sent to the customer stay consistent.

## Invoices

Invoices are PDFs rendered from the stored order lines with one tax summary row per
rate, each the sum of line taxes at that rate. The shop's invoice numbering is
`LRD-<year>-<sequence>`, issued by a Postgres sequence per year, never reused, and
assigned when the order is written, not when the PDF is rendered.

## Price changes and rate changes

A rate change does not change shelf prices: prices are tax-inclusive and set by the
shop. A rate rise therefore lowers the shop's net margin until prices are reviewed.
`larder-admin prices net-report --rate-change food_reduced=0.07` lists every variant's
net price before and after a hypothetical change, which finance asked for when a
reduced-rate change was discussed publicly in the autumn. No rate has changed since
the spec shipped.

Orders placed before a rate change and refunded after it are refunded at the rate
stored on the order line, never the current one.

## Rollout

Per-line rounding, regions file, and computed bundle categories shipped on
2026-05-13. Four gift boxes changed from `food_reduced` to `standard`; the past orders
were handed to finance. The 9385 range was added on 2026-11-29.

The export has run every night since 2026-05-14 with zero reconciliation
differences. Rates have not changed since launch.
