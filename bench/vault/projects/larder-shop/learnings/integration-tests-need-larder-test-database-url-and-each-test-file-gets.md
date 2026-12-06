---
title: Integration tests need LARDER_TEST_DATABASE_URL and each test file gets its own schema
uuid: 456db43f-32b0-4831-a32c-3205f5f200eb
summary: Tests that touch Postgres are skipped unless LARDER_TEST_DATABASE_URL is set; the harness
  creates a schema t_<pid>_<n> per test file, runs brinejar migrations into it, and drops it after,
  so files run in parallel safely.
created: '2026-01-08T15:10:44Z'
updated: '2026-01-08T15:10:44Z'
---
Unit tests run with `npm test` and need nothing. Tests under `tests/db/` and
`tests/http/` need a real Postgres, and the harness in `tests/support/db.ts` skips
them with a single line when the variable is missing:

```
skip: LARDER_TEST_DATABASE_URL is not set (tests/db, tests/http)
```

For each test file the harness:

1. creates schema `t_<pid>_<n>` (process id plus a counter, so parallel workers never
   collide),
2. runs every `brinejar` migration with `search_path` set to that schema,
3. hands the test a pool whose connections all have that `search_path`,
4. drops the schema with `CASCADE` in the after-hook.

Migrations take about 1.4 seconds per file. Do not switch to one shared schema with
truncation between tests: the reservation tests rely on row locks held across two
connections, and truncation would wait on them.

A schema left behind by a killed run is harmless. `npm run test:db:clean` drops every
schema matching `t\_%`.

CI sets the variable to the Postgres service container. The database user needs
`CREATE` on the database, not superuser.

## Read when

- database tests are skipped locally
- a test fails only when run in parallel
