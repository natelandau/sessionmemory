---
title: Submitted records keep the form version they were filled on, and only drafts upgrade
uuid: 64c16722-f98a-4e10-8b57-589255320d0c
summary: A record in submitted or synced state is never passed through DraftUpgrader; editing
  it after a form change opens it on its own version, and the server validates it against that
  version too.
created: '2026-09-09T11:05:33Z'
updated: '2026-09-09T11:05:33Z'
---
`records.form_version` is fixed once a record leaves `draft`. Reopening a submitted
record to correct it (allowed until the office locks it) renders it with the schema
of that version, loaded from `forms` on the device or fetched with
`GET /v2/forms/{formId}/schema?version=<n>` if the device has pruned it.

Reasons:

- reports on the server group answers by form version; a silent upgrade would move an
  inspection between report columns,
- an upgrade can orphan values, which is acceptable in a draft the surveyor is still
  filling but not in a record the office already reviewed.

The server agrees: it validates a push against the record's `form_version`, and keeps
every published schema version for 365 days after a newer one is published. A device
that needs a version older than that gets `410 schema_retired`, and the record opens
read-only with "This form version is no longer available. Ask the office to update
this record."

## Read when

- a corrected record shows an old layout
- seeing 410 schema_retired
