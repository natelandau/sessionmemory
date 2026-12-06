---
title: Moderation filters and room bans
created: '2026-06-09T09:00:00Z'
updated: '2026-06-19T12:00:00Z'
status: shipped
---
# Moderation filters and room bans

Give room moderators and the trust team tools to keep rooms usable: automatic word
filters that mask, hold, or reject messages, a queue to review held messages, and
per-room bans and mutes that take effect on live connections at once.

## Goals

- Filter every message body before it is stored or broadcast.
- Three outcomes per pattern: mask the words, hold the message for review, or reject.
- Filter changes take effect without a deploy.
- A ban removes a user from a room's live traffic within a second, on every node.
- Filtering adds under 50 microseconds to a send at p99.

## Non-goals

- Machine-learning classifiers. The word lists are the whole automatic layer for now.
- Filtering usernames or room names; those go through the account service.
- Account-wide bans. Those revoke sessions in the account service, which already
  closes every socket with 4001.
- Images and links. Link previews are not built yet.

## Design

### Word lists

Plain text files in `moderation.wordlist_dir` (default `/etc/parley/wordlists`),
mounted from the `parley-wordlists` ConfigMap so they can change without a release.
One entry per line:

```
# comments start with a hash
hold  freecoins
mask  darnit
reject  <a pattern the trust team owns>
```

A line without an action uses `moderation.default_action` (`hold`). Patterns are
literal substrings of the normalized text, not regular expressions. Regular
expressions were refused because one bad pattern can make matching take seconds and
because nobody on the trust team writes them.

### Matching

`hushgate` is a small library written for this project. It compiles all entries into
one Aho-Corasick automaton and scans text once, returning every match with its
action and byte offsets. The compiled automaton is stored with `:persistent_term.put/2`,
so a lookup copies nothing. A body of 4,000 characters scans in 18 microseconds with
1,800 entries loaded.

The strictest action among all matches wins: `reject` over `hold` over `mask`.

### Normalization

Text is normalized before matching; the stored body is never changed.
`Parley.Moderation.normalize/1`:

1. NFKC (fullwidth letters and ligatures become plain letters).
2. Remove every code point in Unicode category Cf, which includes zero-width spaces
   and joiners and the word joiner.
3. Lowercase.
4. Map confusable characters with `priv/moderation/confusables.tsv` (Cyrillic and
   Greek look-alikes to Latin, about 600 entries).
5. Collapse runs of one letter longer than 2 to 2.

Because offsets in the normalized text do not line up with the original, masking
maps each match back through an offset table built during normalization, and replaces
each grapheme of the original span with `*`.

Steps 1 to 4 were added in the week after launch; see Rollout. Spaces are kept, so
spaced-out words pass. Matching across spaces was tested and produced too many false
positives in ordinary sentences.

### Outcomes

| action | stored | sender | room |
| --- | --- | --- | --- |
| mask | yes, masked body | ack, sees masked text | masked `msg` |
| hold | yes, `state = 'held'` | ack with `held: true` | nothing |
| reject | no | error `moderation_rejected` | nothing |

A held message keeps its id. Releasing it broadcasts `msg` with that id, so it lands
in history where it was sent. Releasing with `POST /api/moderation/{id}/release` or
dismissing with `POST /api/moderation/{id}/dismiss` is limited to the room's
moderators and the trust team. History hides held messages from everyone but the
sender and moderators.

Held messages not reviewed within `moderation.hold_expiry_h` (72) hours are
dismissed by the nightly job; the sender gets `{"op": "notice", "code":
"moderation_expired", "id": ...}` on next connect.

### Reload

```
bin/parley rpc "Parley.Moderation.reload()"
```

compiles the lists on the node that runs it and, if that succeeds, multicasts the
reload to every node with `:erpc.multicall/4`. Any node whose compile fails keeps its
current automaton and reports the file and line:

```
moderation: wordlists/spam.txt:41: unknown action "hide", keeping 1832 entries
```

Reloads are manual on purpose. Replacing a `:persistent_term` value triggers a global
garbage collection pass over every process that might hold the old term, which with
200,000 processes on a node takes about 300 ms of scheduler time. A file watcher that
fired on every ConfigMap sync would do that every minute.

At boot there is no previous automaton, so a list that fails to compile stops boot.

### Bans and mutes

```sql
CREATE TABLE room_bans  (room_id text, user_id text, until timestamptz, reason text,
                         banned_by text, PRIMARY KEY (room_id, user_id));
CREATE TABLE room_mutes (room_id text, user_id text, until timestamptz,
                         muted_by text, PRIMARY KEY (room_id, user_id));
```

A ban, through `POST /api/rooms/{room}/bans`, is applied by the room process: insert
the row, send `{"op": "removed", "room": ..., "reason": "banned", "until": ...}` to
each of the user's sockets in the room, unsubscribe them, remove the user from
presence without a grace period, and delete the membership row. The socket stays
open, because it carries the user's other rooms.

The ban is checked again at send, because a subscription on another node can lag the
ban by a few milliseconds. A later `join` gets `banned` with `until`.

A mute keeps membership and read access; sends fail with `muted`. Both expire by
`until`; the room checks it on each attempt, so expiry needs no job.

## Metrics

- `parley_moderation_matches_total{action, list}`: matches by action and by the file
  the matching entry came from, so the trust team can see which list does the work.
- `parley_moderation_held_pending`: held messages waiting for review, cluster-wide,
  refreshed every minute from Postgres. Alert above 500, which means nobody is
  working the queue.
- `parley_moderation_reloads_total{result}` with `ok` or `error`.
- Every reject and hold is logged with room id, sender id, action, and the matched
  entry's file and line, never the message text, so the logs hold no user content.

## Alternatives considered

- **Regular expressions per entry**: flexible, but catastrophic backtracking is one
  pasted pattern away, and scanning 1,800 regexes per message measured 2.1 ms.
- **Filtering in the client**: trivially bypassed.
- **Closing the socket on ban**: kicks the user out of every room, not one.
- **Storing the automaton in each room process**: 1,800 entries compile to about 1.4 MB;
  times thousands of rooms per node.

## Testing

- `NormalizeTest`: a table of bypass strings collected in the first week, each with
  its expected normalized form, including fullwidth, zero-width, Cyrillic
  look-alikes, and repeated letters.
- `HushgateTest`: overlapping matches, strictest action wins, offsets map back to the
  original for masking across multi-byte graphemes.
- Reload (tag `cluster`): a bad file on one node keeps the old automaton there and
  the new one elsewhere, and the call returns the error.
- Ban (tag `cluster`): a user with sockets on two nodes is removed from both within
  100 ms; their other rooms keep working.
- Benchmark: 4,000-character bodies against the production list of 1,800 entries:
  18 microseconds p50, 31 microseconds p99.

## Rollout

Shipped 2026-06-11 in 0.13.0 with the trust team's initial list of 1,640 entries and
no normalization beyond lowercasing. Within three days the queue showed the first
list being bypassed with zero-width spaces between letters, then fullwidth letters,
then Cyrillic `а` and `о` in place of Latin ones. Each was added as a normalization
step on 2026-06-12, 06-13, and 06-15, in that order, and the confusables table on
06-15 as well. Letter-run collapsing was added on 2026-06-17 after `freeeeecoins`.

The trust team's guidance for writing entries, agreed on 2026-06-19: lowercase plain
letters only, no letter repeated more than twice in a row, no leading or trailing
spaces, and one word or short phrase per line.

Held messages count against the sender's room send bucket like any other send, so a
bot cannot fill the review queue faster than 1 message per second per room. The first
build refunded the token for a held message, and on 2026-06-14 one account put 2,300
messages into the queue in an afternoon; 0.13.1 removed the refund.
