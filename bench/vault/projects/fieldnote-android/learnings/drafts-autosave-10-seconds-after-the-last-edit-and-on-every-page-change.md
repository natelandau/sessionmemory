---
title: Drafts autosave 10 seconds after the last edit and on every page change
uuid: 0922182b-ded2-48dc-9423-f83b5c0afb17
summary: drafts.autosave_seconds (default 10) debounces writes to the local database while a
  surveyor types; moving to another form page or backgrounding the app saves at once.
created: '2026-01-12T11:02:17Z'
updated: '2026-01-12T11:02:17Z'
---
The capture screen keeps the open draft in a `DraftEditor` held by the screen's
ViewModel. Every field change marks it dirty, and a debounced coroutine writes the
whole draft to `records.values_json` once no edit has arrived for
`drafts.autosave_seconds` (default `10`).

Three events skip the debounce and save immediately:

- moving to another page of the form (`onPageChanged`),
- `Lifecycle.Event.ON_STOP`, which covers the home button, an incoming call, and the
  camera app taking over,
- pressing Submit, which saves and then validates.

A value of `0` saves on every keystroke. It was tried on a low-end test phone and a
long free-text field stuttered visibly, since each save rewrites the full JSON. Values
above `60` are clamped to `60` with the log line
`config: drafts.autosave_seconds 300 clamped to 60`.

The debounce is the reason a draft can be up to 10 seconds behind what is on screen
if the process is killed outright. `SavedStateHandle` covers the gap for process
death; nothing covers a hard power-off.

## Read when

- a surveyor reports losing the last few words they typed
- changing how often drafts are written
