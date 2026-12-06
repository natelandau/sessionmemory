---
title: A frame larger than socket.max_frame_bytes closes the socket with code 4009
uuid: baddd84e-9e17-4afd-9d23-438ca84c570c
summary: The gateway refuses any websocket frame over 65536 bytes (64 KiB) and closes with
  4009 frame_too_large before decoding JSON; this byte limit is separate from the
  4000-character body limit on messages.
created: '2026-01-14T10:05:47Z'
updated: '2026-02-09T14:40:00Z'
---
`socket.max_frame_bytes` (default 65536) is passed to the websocket handler as its
maximum frame size, so an oversized frame is rejected while it is still being read,
and the server never buffers or decodes it. The socket closes with:

```
close 4009 frame_too_large
```

It is a close and not an error frame because the server cannot tell where the next
frame starts once it has stopped reading this one.

The message body limit is a different check that runs later, in the room process,
on the decoded text: `messages.max_body_chars` (4000). A body of 4000 characters of
4-byte emoji is 16 KB, well under the frame limit, so a client that respects the body
limit never hits 4009. A client that sees 4009 is sending something other than chat
text, usually a base64 image pasted into the body.

Raising the frame limit has a memory cost: every socket process may hold one full
frame, and a node carries up to 40,000 sockets.

## Read when

- a client is disconnected with close code 4009
- someone asks to raise the message size limit
