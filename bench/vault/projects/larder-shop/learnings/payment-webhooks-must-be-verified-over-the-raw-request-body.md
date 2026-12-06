---
title: Payment webhooks must be verified over the raw request body
uuid: a7df7836-ff44-4191-91bf-5a590ed9a11a
summary: The /hooks/psp route reads the body as a Buffer before any JSON parsing, because the
  signature is an HMAC over the exact bytes; re-serialized JSON changes key order and whitespace
  and every event failed with bad_signature.
created: '2026-02-26T15:02:47Z'
updated: '2026-02-26T15:02:47Z'
---
The payment provider signs each webhook with HMAC-SHA256 using
`LARDER_PSP_WEBHOOK_SECRET`. The header looks like:

```
Psp-Signature: t=1772118000,v1=5f2c9e0a...
```

and the signed message is `${t}.${rawBody}`.

The router's JSON body middleware ran before the webhook handler, so the handler only
had the parsed object. Calling `JSON.stringify` on it produced different bytes (no
spaces after colons, and numbers like `1.50` came back as `1.5`), and every event was
rejected:

```
400 {"error":"bad_signature"}
```

The fix: `/hooks/psp` is registered with `bodyMode: "raw"`, which skips the JSON
middleware and gives the handler a `Buffer`. `verifyPspSignature(raw, header, secret)`
in `packages/psp-client` checks the HMAC with `timingSafeEqual`, and only then is the
buffer parsed.

Any proxy or middleware that decompresses, trims, or re-encodes the body breaks this
the same way. The test `webhook-signature.test.ts` posts a fixture byte for byte from
a recorded event.

## Read when

- every webhook fails with bad_signature
- adding middleware in front of /hooks/psp
