---
title: Form schemas refresh every 12 hours with If-None-Match and on pull-to-refresh in the form list
uuid: abb24d8f-7898-4ae3-8f76-7cc9efc455b2
summary: forms.schema_refresh_hours (default 12) sets the background check; each request
  sends the stored ETag so an unchanged form costs a 304 with no body.
created: '2026-01-28T16:30:09Z'
updated: '2026-01-28T16:30:09Z'
---
`GET /v2/forms` returns the list of forms assigned to the account with a version and
an ETag each. The app fetches a form's schema (`GET /v2/forms/{formId}/schema`) only
when the version is newer than the stored one, sending `If-None-Match` with the stored
ETag.

When it checks:

- at most every `forms.schema_refresh_hours` (default `12`), on the next sync after
  the interval passes,
- on pull-to-refresh in the form list, which ignores the interval,
- at sign-in.

Never while a form is open. A schema that arrives mid-capture is stored and used for
the next new draft; the open draft keeps its version.

Crews in areas with no signal for days still work: the stored schema has no expiry,
and the app never blocks capture because a refresh is overdue. The form list shows
"Checked 3 days ago" under the title once a refresh is more than 24 hours late.

## Read when

- a form change on the server has not reached devices
- adding a new reason to refresh schemas
