---
title: The admin API token file must be mode 0600 or rjsched exits at start
uuid: ec0c986b-46c7-4c6b-92dc-5c231e342e13
summary: rjsched reads the bearer token from admin.token_file and refuses to start with
  "admin - token file /etc/rjsched/admin.token is mode 0644, want 0600 or stricter" when
  group or others can read it.
created: '2026-05-14T10:21:17Z'
updated: '2026-05-14T10:21:17Z'
---
The admin API authenticates every request except `/healthz` and `/readyz` with
`Authorization: Bearer <token>`. The token is read once at start from
`admin.token_file`; there is no inline `admin.token` key, so the secret never sits in
`rjsched.toml`, which is often committed.

At start `rjsched` stats the file and exits with code 2 if any group or other bits are
set:

```
admin: token file /etc/rjsched/admin.token is mode 0644, want 0600 or stricter
```

In Kubernetes, mount the secret with `defaultMode: 0400`; the default 0644 trips the
check.

Trailing whitespace and a final newline are stripped. A token shorter than 32 bytes
is refused. The comparison uses `subtle.ConstantTimeCompare`.

Rotating the token needs a restart; `SIGHUP` reloads only log level and queue
concurrency.

## Read when

- rjsched exits at start mentioning the token file
- rotating the admin token
