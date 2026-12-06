---
title: Edits merge field by field using knotclock timestamps, and the later timestamp wins a field both devices changed
uuid: 214e5c8a-2d68-4ec2-9fb8-2ba24a41df20
summary: Each field value in record_fields carries a hybrid logical clock timestamp; a pull
  compares timestamps per field path, so two crew members editing different fields of the
  same site record both keep their changes.
created: '2026-04-09T14:08:37Z'
updated: '2026-04-09T14:08:37Z'
---
Since database version 3, a record's values live in `record_fields`
(`record_id`, `field_path`, `value_json`, `hlc`), one row per field. Writing a field
stamps it with `knotclock.now()`, a 64-bit value: 48 bits of physical milliseconds,
12 bits of logical counter, 4 bits of a per-install tiebreak.

On pull, for each incoming field:

- local `hlc` lower: the incoming value replaces it,
- local `hlc` higher: the local value stays and is pushed on the next sync,
- equal: the tiebreak bits decide, which never happens for two different devices.

Receiving a value also advances the local clock past the incoming timestamp
(`knotclock.observe`), so the next local edit is always ordered after anything the
device has seen.

What this does not do: merge inside a value. Two people editing the same free-text
notes field still lose one version; the loser's text is kept in
`record_field_conflicts` and shown as "Another edit replaced your notes" with a Restore
button.

## Read when

- explaining why one person's change won
- adding a field type that stores structured values
