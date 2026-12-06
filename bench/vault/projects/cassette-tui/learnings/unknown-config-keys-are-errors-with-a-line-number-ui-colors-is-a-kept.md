---
title: Unknown config keys are errors with a line number; ui.colors is a kept alias for ui.theme
uuid: fda1e09a-1bcb-4b4f-bc50-0d2b8201010f
summary: 'cassette.toml is parsed with deny_unknown_fields so a typo fails with "config: unknown
  key `playback.bufer_frames` at line 4", and the old key ui.colors stays accepted as an alias
  until 1.0.'
created: '2026-10-20T11:54:38Z'
updated: '2026-10-20T11:54:38Z'
---
Silently ignored typos were the most common config complaint: a misspelled key did
nothing and nobody noticed. Every config struct now uses `#[serde(deny_unknown_fields)]`,
and the loader maps the error to the key's full dotted path and line:

```
config: unknown key `playback.bufer_frames` at line 4 of ~/.config/cassette/cassette.toml
```

The loader also suggests a close match when one exists (`did you mean buffer_frames?`),
by edit distance of at most 2.

`ui.colors` was renamed to `ui.theme` in the June release. It is still accepted
through `#[serde(alias = "colors")]` and logs a deprecation warning. The alias is
scheduled to go at 1.0. Setting both is an error.

## Read when

- adding or renaming a config key
- a user's config stops loading after an upgrade
