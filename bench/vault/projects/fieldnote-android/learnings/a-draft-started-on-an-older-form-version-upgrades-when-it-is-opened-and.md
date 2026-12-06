---
title: A draft started on an older form version upgrades when it is opened, and values whose field changed type move to orphaned values
uuid: f05019aa-cfcc-4454-8ede-24fe6bd2b0fe
summary: DraftUpgrader maps values by each field's stable key; a removed field or a type change
  that cannot convert keeps the old value in orphaned_values, shown in a panel on the draft,
  never dropped silently.
created: '2026-09-09T14:36:51Z'
updated: '2026-09-09T14:36:51Z'
---
When a draft's `form_version` is older than the newest stored version of its form,
opening it runs `DraftUpgrader` before the first page renders. Fields are matched by
`key` (stable across versions), never by position or label.

For each old value:

| Situation | Result |
| --- | --- |
| same key, same type | kept |
| same key, convertible type (`integer` to `decimal`, `select_one` to `select_multiple`, any to `text`) | converted and kept |
| same key, other type change | moved to `orphaned_values` |
| key removed | moved to `orphaned_values` |
| `select_one` choice no longer offered | moved to `orphaned_values` |

The draft shows "3 values from the previous form version" at the top; the panel lists
each with its old label so the surveyor can retype it. Orphans are synced with the
record as `_orphaned` so the office can see them too.

New required fields leave the draft incomplete; Submit lists them as usual.

The upgrade runs in one transaction and only once per version step. A draft two versions
behind runs both steps in order, using each intermediate schema, which the device keeps
(`forms.keep_versions`, default `5`).

## Read when

- values disappear after a form update
- changing the form upgrade rules
