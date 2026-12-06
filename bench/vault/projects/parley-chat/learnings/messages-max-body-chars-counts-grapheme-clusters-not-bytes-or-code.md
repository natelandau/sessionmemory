---
title: messages.max_body_chars counts grapheme clusters, not bytes or code points
uuid: 93b36367-f310-4988-9d8a-ed30b34bda76
summary: The 4000-character body limit uses String.length/1, so a family emoji built from
  seven code points counts as one character; the web client must count the same way or
  its counter disagrees with the server's body_too_long error.
created: '2026-02-09T14:31:20Z'
updated: '2026-02-09T14:31:20Z'
---
A body over `messages.max_body_chars` (default 4000) is refused by the room process:

```json
{"op": "error", "ref": 12, "code": "body_too_long", "max": 4000, "length": 4012}
```

The length is `String.length(body)`, which counts extended grapheme clusters. That
was chosen so the limit matches what a person sees: a flag, a skin-tone emoji, or a
ZWJ family sequence each count as 1.

The first web client counted with `body.length` in JavaScript, which is UTF-16 code
units. A message of 1500 emoji showed "3000 / 4000" in the composer and was accepted;
a message of 2500 plain letters with accents in decomposed form showed under 4000 and
was also accepted. The two never disagreed in the dangerous direction, but the
counter looked wrong. The client now uses `Intl.Segmenter` with
`granularity: "grapheme"`.

Bytes are bounded separately by the 64 KiB frame limit. Code points are never used
for any limit.

## Read when

- a body_too_long error disagrees with the client's character counter
- changing the message length limit
