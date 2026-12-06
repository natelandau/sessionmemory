---
title: Test sync under Doze with adb shell dumpsys deviceidle force-idle, then step through maintenance windows
uuid: ea3707cb-e783-4aa8-a4a5-337300dba8ca
summary: Waiting for a real phone to doze takes over an hour; forcing idle and stepping lets a
  test watch fieldnote-sync-periodic defer and then run in a maintenance window, and
  diagnosis shows the WorkManager job state.
created: '2026-06-11T11:58:09Z'
updated: '2026-06-11T11:58:09Z'
---
On an emulator or a USB-connected phone (screen off, unplugged in software):

```
adb shell dumpsys battery unplug
adb shell dumpsys deviceidle force-idle
adb shell dumpsys deviceidle step        # repeat to reach IDLE_MAINTENANCE
adb shell dumpsys jobscheduler | grep app.fieldnote.android
adb shell dumpsys deviceidle unforce
adb shell dumpsys battery reset
```

What to expect: in `IDLE` the periodic sync job shows as waiting with the
`DEVICE_NOT_DOZING` constraint unsatisfied; one `step` into `IDLE_MAINTENANCE` lets it
run. Expedited work from Submit is not held by Doze.

To see WorkManager's own view, the debug build includes the diagnostics receiver:

```
adb shell am broadcast -a "androidx.work.diagnostics.REQUEST_DIAGNOSTICS" -p app.fieldnote.android
adb logcat -s WM-DiagnosticsWrkr
```

App standby buckets matter too: `adb shell am set-standby-bucket app.fieldnote.android rare`
reproduces the long delays seen on phones where the app was not opened for days.

## Read when

- reproducing a report that sync did not run overnight
- testing background work
