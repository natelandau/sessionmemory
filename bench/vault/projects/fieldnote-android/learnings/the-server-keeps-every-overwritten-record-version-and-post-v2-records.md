---
title: The server keeps every overwritten record version, and POST /v2/records/{id}/restore brings one back
uuid: 4aa53237-f5d8-4321-a810-74bc81674354
summary: Each accepted push stores the replaced version in submission_history for 180 days;
  a restore takes the version number from GET /v2/records/{id}/versions and arrives on
  devices as an ordinary change on the next pull.
created: '2026-03-19T13:52:06Z'
updated: '2026-03-19T13:52:06Z'
---
When the survey server accepts a push that changes a record, it copies the previous
row into `submission_history` with a version number, the pushing device id, and the
server receive time. History is kept 180 days.

To find and restore lost edits:

```
GET  /v2/records/{id}/versions          # newest first: version, device_id, received_at
GET  /v2/records/{id}/versions/{n}      # full values of version n
POST /v2/records/{id}/restore?version=n # makes version n current again
```

`restore` needs the `records:admin` scope, which no device token has; it is run from
the server's admin console or with an admin token. The restored values are written as
a new version, so a restore can itself be undone.

On devices nothing special happens: the restored record is a normal change and arrives
on the next pull. A device with an unsynced local edit to the same record will push it
afterwards and win under whatever conflict rule is current, so ask the crew to sync
first.

## Read when

- a surveyor reports that edits disappeared after a sync
- recovering data after a conflict
