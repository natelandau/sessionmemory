---
title: A form schema with an unknown widget type is rejected and the device keeps the previous version
uuid: 54ee7947-d347-4c1a-8d60-8eeb11c28b1e
summary: formquarry fails the whole parse on a widget it does not know, naming the JSON path;
  the form list keeps the last good version and shows "Update needed" so a newer server
  schema never leaves a crew with no form at all.
created: '2026-01-28T13:40:22Z'
updated: '2026-01-28T13:40:22Z'
---
`formquarry` maps each `widget` string in a downloaded schema to a Compose renderer.
An unknown value fails the parse of the whole schema:

```
FormquarryParseException: unknown widget "signature2" at /pages/2/fields/5
```

`FormRepository.refresh()` catches only `FormquarryParseException`, logs it with the
form id and version, and leaves the stored row in `forms` untouched. The form list then
shows the old version with an "Update needed" chip; tapping it opens the Play Store
listing.

Partial rendering (skipping the unknown field) was rejected: a skipped field might be
required on the server, and the submission would be refused hours later with no way
to fill it in the field.

Server authors can declare a fallback: a field with `"widget": "signature2",
"fallback": "text"` renders as text on app versions that lack `signature2`. Only the
`text`, `number`, and `select_one` widgets are allowed as fallbacks.

## Read when

- a form stops updating on some devices after a server change
- FormquarryParseException in the logs
