---
title: Moderation word lists reload with Parley.Moderation.reload() and a list that fails to compile keeps the old one
uuid: 089930c8-ddca-46ba-9674-3cda0620e18c
summary: Lists under moderation.wordlist_dir are compiled into a hushgate trie at boot and
  on reload over rpc on every node; a syntax error in any file logs the file and line and
  leaves the running trie unchanged.
created: '2026-06-15T09:46:27Z'
updated: '2026-06-15T09:46:27Z'
---
Word lists are plain files in `moderation.wordlist_dir` (default
`/etc/parley/wordlists`), mounted from the `parley-wordlists` ConfigMap. Each line is
`<action> <pattern>`, where action is `mask`, `hold`, or `reject`.

To reload after editing the ConfigMap (the mount updates within about a minute):

```
bin/parley rpc "Parley.Moderation.reload()"
```

That runs on one node and multicasts the reload to every node through
`:erpc.multicall`, returning `{:ok, entries: 1832}` or the first error. The compiled
trie is stored in `:persistent_term`, so readers pay nothing per lookup; the cost is a
global GC pass on every reload, which is why reloads are manual and not on a file
watch.

A bad line does not take the filter down:

```
moderation: wordlists/slurs.txt:41: unknown action "hide", keeping 1832 entries
```

The node keeps serving with the previous trie. At boot there is no previous trie, so
a bad list stops boot instead.

Patterns are matched against the normalized text, so write them in lowercase plain
letters.

## Read when

- editing moderation word lists
- a reload reports an error
