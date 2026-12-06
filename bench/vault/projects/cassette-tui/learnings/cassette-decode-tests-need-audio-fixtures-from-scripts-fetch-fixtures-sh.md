---
title: cassette-decode tests need audio fixtures from scripts/fetch-fixtures.sh
uuid: 43c243ee-0945-46ce-9f76-663f8330df68
summary: Audio test fixtures are not in git; scripts/fetch-fixtures.sh downloads them into
  tests/fixtures/audio and checks each against the sha256 pinned in fixtures.lock.
created: '2026-02-03T08:47:09Z'
updated: '2026-02-03T08:47:09Z'
---
The decoder tests open real FLAC, MP3, Ogg Vorbis, and WAV files. They total about
60 MB, so they are not committed. Run this once per checkout:

```bash
scripts/fetch-fixtures.sh
```

It downloads into `crates/cassette-decode/tests/fixtures/audio/` and verifies each
file against `fixtures.lock`, one `sha256  filename` line per file. A mismatch stops
the script with `fixture hash mismatch: gapless-48k.flac`.

Without the fixtures, `cargo test -p cassette-decode` does not fail. Each test
that needs a file calls `fixture!("name")`, which marks the test ignored with the
reason `fixture missing, run scripts/fetch-fixtures.sh`. CI runs the script first, so
a missing fixture there fails the job.

## Read when

- running decoder tests in a fresh checkout or worktree
- adding a new audio fixture (add its hash to fixtures.lock)
