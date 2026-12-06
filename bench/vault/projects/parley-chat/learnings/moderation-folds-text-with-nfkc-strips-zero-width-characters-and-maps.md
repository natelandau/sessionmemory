---
title: Moderation folds text with NFKC, strips zero-width characters, and maps confusables before matching word lists
uuid: 9c25d965-169f-4752-bb5c-3bde6d32b0cf
summary: hushgate matches the normalized form of a body, never the raw text; zero-width
  joiners, fullwidth letters, and Cyrillic look-alikes all bypassed the first filter,
  so normalization now runs NFKC, deletes Unicode format characters, lowercases, and
  applies the confusables map.
created: '2026-06-12T13:58:44Z'
updated: '2026-06-17T16:05:00Z'
---
`Parley.Moderation.normalize/1` produces the string that `hushgate` matches against.
The stored and displayed body is never changed. Steps in order:

1. `:unicode.characters_to_nfkc_binary/1`, which turns fullwidth `ｂａｄ` and
   ligatures into plain letters;
2. remove every code point in general category Cf (format), which covers U+200B zero
   width space, U+200C, U+200D, and U+2060 word joiner;
3. `String.downcase/1`;
4. map confusables with the table in `priv/moderation/confusables.tsv` (Cyrillic `а`
   to Latin `a`, Greek `ο` to `o`, and about 600 more);
5. collapse runs of the same letter to two, so `baaaad` matches `baad` entries.

Each of steps 1 to 4 was added after a real bypass in the first week. Step 5 is why
word list entries must be written with doubled letters at most.

Step 2 deletes, not replaces with a space, so `b<U+200B>ad` with a zero-width space is
`bad`. Spaces are not removed, so `b a d` still passes; matching across spaces caused
too many false positives ("rob a dentist").

## Read when

- a filtered word gets through with odd characters
- adding entries to a word list
