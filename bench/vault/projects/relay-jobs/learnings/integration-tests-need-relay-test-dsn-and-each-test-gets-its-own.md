---
title: Integration tests need RELAY_TEST_DSN and each test gets its own Postgres schema
uuid: a3268761-f7d1-4e25-bcb7-e0aa55b16988
summary: go test ./... skips database tests unless RELAY_TEST_DSN is set; internal/testschema
  creates a schema named after the test and drops it in t.Cleanup, so tests run in parallel
  on one database.
created: '2026-01-20T11:08:37Z'
updated: '2026-01-20T11:08:37Z'
---
Tests that need Postgres call `testschema.New(t)`, which:

- skips the test with `RELAY_TEST_DSN not set` if the variable is empty, except when
  `CI=true`, where it fails instead;
- creates a schema `t_<sanitized test name>_<6 random chars>`;
- runs every migration into it;
- returns a pool whose `search_path` is that schema;
- drops the schema with `CASCADE` in `t.Cleanup`.

Because each test has its own schema, tests call `t.Parallel()` freely. The only
shared state is advisory locks, which are database-wide, so election tests take a
random `lock_key` from `testschema.LockKey(t)`.

Locally: `make pg-up` starts Postgres 16 in a container on port 55432, and
`export RELAY_TEST_DSN=postgres://relay:relay@localhost:55432/relay_test?sslmode=disable`. <!-- betterleaks:allow -->

A test killed mid-run leaves its schema behind; `make pg-clean` drops every `t_%`
schema.

## Read when

- running the test suite locally
- writing a test that touches Postgres
