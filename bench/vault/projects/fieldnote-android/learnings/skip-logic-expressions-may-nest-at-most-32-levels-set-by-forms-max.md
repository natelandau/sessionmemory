---
title: Skip-logic expressions may nest at most 32 levels, set by forms.max_expression_depth
uuid: de9ac885-bcf0-437a-9371-b0f392ae86b9
summary: formquarry evaluates relevant and constraint expressions recursively; a generated
  form with deeper nesting overflowed the main thread's stack, so parsing now refuses depth
  over forms.max_expression_depth (default 32).
created: '2026-01-28T15:05:48Z'
updated: '2026-01-28T15:05:48Z'
---
Fields carry two expression kinds: `relevant` (show the field only when true) and
`constraint` (reject the value when false). `formquarry` parses both into a tree and
evaluates it recursively on the main thread whenever an input changes.

A form exported from a spreadsheet tool chained 400 `or` clauses without grouping,
which produced a 400-deep tree. Evaluating it threw `StackOverflowError` on a phone
with a 1 MB main-thread stack.

The parser now counts depth and refuses the schema:

```
FormquarryParseException: expression depth 401 exceeds 32 at /pages/0/fields/3/relevant
```

The limit is `forms.max_expression_depth` in the deployment profile, default `32`,
maximum `128`. A flat chain of `or` with the same operator is folded into one n-ary
node before the depth check, so the 400-clause form now parses at depth 2. Only
genuinely nested expressions count.

## Read when

- a large form fails to download with an expression depth error
- StackOverflowError while filling a form
