---
title: Linux release binaries are glibc builds on Debian bullseye, not static musl
uuid: e945af39-de42-48db-bc90-d5c512be0517
summary: A static musl build could not link libasound, so Linux release binaries are built
  for x86_64 and aarch64 glibc inside a debian:bullseye container to run on older distributions.
created: '2026-09-22T12:54:51Z'
updated: '2026-09-22T12:54:51Z'
---
The release workflow tried `x86_64-unknown-linux-musl` for a single static binary. The
`alsa` backend of `sinkhole` links `libasound`, which has no usable static build, and
building without that backend left a player that cannot make sound on most systems.

Linux releases are now `x86_64-unknown-linux-gnu` and `aarch64-unknown-linux-gnu`,
built inside a `debian:bullseye` container. A binary links against the glibc it was
built with or older, so building on an old distribution makes it run on newer ones.
Building on the CI runner's newer image produced
`version GLIBC_2.34 not found` on older systems.

The macOS release is one universal binary (see the release log from September).

## Read when

- changing the release workflow or adding a Linux target
- a user reports a GLIBC version error
