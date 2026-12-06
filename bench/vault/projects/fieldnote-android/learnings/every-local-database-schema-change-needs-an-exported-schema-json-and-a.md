---
title: Every local database schema change needs an exported schema JSON and a kilnmigrate step or verifySchemaExports fails the build
uuid: cc5eb5da-912c-4ce5-ad4c-e28827891fa6
summary: The core db module exports each schema version to core/db/schemas/<n>.json; the
  verifySchemaExports Gradle task fails CI when the current schema has no export or no
  migration from the previous version.
created: '2026-01-12T16:11:04Z'
updated: '2026-01-12T16:11:04Z'
---
`fieldnote.db` is versioned with `kilnmigrate`. Each version has:

- a schema export at `core/db/schemas/<version>.json`, written by the annotation
  processor when `kilnmigrate.exportSchemas=true` (set in `core/db/build.gradle.kts`),
- a `Migration(from, to)` object registered in `FieldnoteMigrations.ALL`.

`./gradlew :core:db:verifySchemaExports` runs in CI before unit tests. It fails with

```
kilnmigrate: schema version 2 has no export at core/db/schemas/2.json
```

or

```
kilnmigrate: no migration path from 1 to 2 (registered: [])
```

Never edit an exported JSON by hand. If a migration was wrong and has not shipped,
delete the export, fix the entity, and rebuild; if it has shipped, add a new version.

`MigrationChainTest` opens the oldest export, inserts one row per table, and runs every
migration in order up to the current version. It runs on the JVM, not an emulator.

## Read when

- adding a column or table to the local database
- CI fails in verifySchemaExports
