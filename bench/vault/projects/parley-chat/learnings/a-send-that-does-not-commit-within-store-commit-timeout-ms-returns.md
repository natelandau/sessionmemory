---
title: A send that does not commit within store.commit_timeout_ms returns store_timeout and the client resends with the same nonce
uuid: f036b785-aecd-4cbf-bd51-26eee6ebf90c
summary: After 2000 ms without a commit the room replies with error code store_timeout;
  the insert may still land, so the client retries with the original nonce and the
  dedupe table turns a late commit into a dup ack instead of a second message.
created: '2026-03-24T09:37:51Z'
updated: '2026-03-24T09:37:51Z'
---
When Postgres is slow, the room process stops waiting after `store.commit_timeout_ms`
(default 2000) and replies:

```json
{"op": "error", "ref": 7, "code": "store_timeout", "retryable": true}
```

The insert is not cancelled. It may commit a moment later. So `store_timeout` means
"unknown", not "failed".

The client's job: resend the same body with the same `nonce`. If the first insert
did commit, the room finds the nonce in the dedupe table and answers with the
original id and `"dup": true`. If it did not, the resend stores the message normally.
Either way exactly one message exists.

The web client retries up to 3 times, 1 s apart, then shows the message as "not
sent" with a retry button that also keeps the nonce.

A timeout does not broadcast. A message whose insert commits after its timeout is in
history but was never pushed live; other members see it on their next history fetch. That gap is rare and accepted.

## Read when

- clients report store_timeout errors
- changing client retry behaviour
