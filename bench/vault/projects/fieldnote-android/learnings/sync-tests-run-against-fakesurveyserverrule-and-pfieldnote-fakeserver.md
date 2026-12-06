---
title: Sync tests run against FakeSurveyServerRule, and -Pfieldnote.fakeServer=true points a debug build at it
uuid: eb4def53-dfe5-4926-be63-b80d8badf4a7
summary: The testing fakeserver module serves the /v2 sync and forms endpoints in-process on
  port 0; JVM tests use the JUnit rule, and a staging debug build built with the Gradle
  property talks to the same fake on the emulator.
created: '2026-02-18T16:44:12Z'
updated: '2026-02-18T16:44:12Z'
---
`:testing:fakeserver` holds `FakeSurveyServer`, an in-process HTTP server that
implements `/v2/forms`, `/v2/sync/push`, and `/v2/sync/changes` with an in-memory store.
It binds port 0 and exposes the chosen port, so parallel test classes never collide.

In JVM tests:

```kotlin
@get:Rule val server = FakeSurveyServerRule(seed = Seeds.twoSitesOneForm)
```

The rule resets the store before each test. `server.failNext(503)` and
`server.delayNext(seconds = 35)` script failures; there is no random fault mode,
because flaky sync tests were costing more than they caught.

For manual testing on an emulator:

```
./gradlew :app:installStagingDebug -Pfieldnote.fakeServer=true
```

The property swaps `BuildConfig.SERVER_URL` for `http://10.0.2.2:8765` and starts the
fake from `./gradlew :testing:fakeserver:run` on the host. It is refused in release
builds: `fieldnote.fakeServer is only allowed in debug variants`.

## Read when

- writing a test that touches sync
- running the app without the staging server
