---
title: A gift box with any non-food item is taxed at the standard rate
uuid: 53d99d24-6cd1-4617-ad4c-b53c15daae97
summary: Products carry a tax_category of food_reduced, standard, or zero; a bundle (gift box) takes
  food_reduced only when every component is food_reduced, otherwise standard for the whole box, per
  mixed_box_rule = "highest".
created: '2026-05-13T16:30:02Z'
updated: '2026-05-13T16:30:02Z'
---
Most of the catalog is groceries at `food_reduced`. Gift boxes are bundles sold as
one product with a list of component variants, and they often include a wooden
board, a knife, or a tea towel.

The tax category of a bundle is computed, not set by hand:

- every component `food_reduced`: the box is `food_reduced`
- any component `standard`: the whole box is `standard`
- `zero` components (printed recipe cards) are ignored

This is `tax.mixed_box_rule = "highest"`. The alternative, splitting the box price
across components by value, was rejected because the shop sets a single box price
and has no per-component price to split by.

Before May the admin let staff pick the box's tax category, and the "Breakfast
crate" with a ceramic jam pot was sold at the reduced rate for four months. The admin
now shows the computed category read-only, with the component that decided it:

```
Tax category: standard (because of: Jam pot, glazed, VAR-8812)
```

Changing a component recomputes the box category in the same transaction, and
purges the box's cached pages.

## Read when

- creating or editing a gift box
- a bundle's tax looks wrong
