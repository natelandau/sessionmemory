---
title: The inventory vendor writes prices with a decimal comma, so its contract sets decimal_separator
uuid: a761f948-4a20-49c9-9a83-2e7246ece0a4
summary: Values like 1.234,50 failed the decimal type and filled quarantine; tallyschema parses them
  once the contract sets decimal_separator to a comma and thousands_separator to a period.
created: '2026-03-18T17:30:08Z'
updated: '2026-03-18T17:30:08Z'
---
`vendor_inventory` files come from a system set to a German locale. Its
`unit_cost` column holds `1.234,50` for one thousand two hundred thirty-four and a
half.

With the default contract, every such row was quarantined:

```
unit_cost: '1.234,50' is not a decimal(12,4)
```

The contract now says:

```yaml
fields:
  unit_cost:
    type: decimal(12,4)
    decimal_separator: ","
    thousands_separator: "."
```

`tallyschema` strips the thousands separator first, then swaps the decimal separator.
A value with two commas is still rejected.

Values are parsed into `Decimal`, never `float`. A float round trip changed `0.1` cent
prices in margin reports.

`vendor_prices` uses a decimal point; do not copy this contract block to it.

## Read when

- a decimal column fills quarantine with comma values
- writing a contract for a European vendor
