"""Transcript reading helpers for the sweep.

Provides a windowed, noise-filtered view of the session transcript so the
sweep only processes content recorded since the last finished manual sweep and skips
system/hook injections that are not meaningful user/assistant turns.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping

NOISE_MARKERS: frozenset[str] = frozenset(
    {
        "<system-reminder>",
        "<recall-memory>",
        "<local-command-caveat>",
        "<local-command-stdout>",
        "<command-name>",
        "<command-message>",
        "<command-args>",
        "<task-notification>",
        "Stop hook feedback:",
        "SessionStart hook additional context:",
        "Base directory for this skill:",
    }
)

# The slash command that runs the sweep in the main session, and the script its
# skill runs last. A successful run of the one inside the other is a boundary.
MANUAL_SWEEP_COMMAND = "/sessionmemory:sweep"
SWEEP_CHECK_SCRIPT = "sweep-check.py"

# The `entrypoint` Claude Code records on every entry of a `claude -p` run.
HEADLESS_ENTRYPOINT = "sdk-cli"
# Claude Code sets the same value in this variable for the hooks it runs.
ENTRYPOINT_ENV = "CLAUDE_CODE_ENTRYPOINT"

_COMMAND_NAME = re.compile(r"<command-name>(.*?)</command-name>", re.DOTALL)
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.DOTALL)


def read_entries(transcript_path: str) -> list[dict[str, Any]]:
    """Parse a JSONL transcript into its object entries, skipping junk lines.

    Blank lines, non-JSON lines, and non-object JSON values are dropped so a
    truncated or partially-flushed transcript never raises. Returns [] when
    the file cannot be read, so callers fail open.
    """
    try:
        raw = Path(transcript_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    entries: list[dict[str, Any]] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


# A bridged session's `bridgeSessionId` is `cse_<id>`, and the same id opens the
# session at claude.ai under a `session_` prefix.
_BRIDGE_ID_PREFIX = "cse_"
_SESSION_URL = "https://claude.ai/code/session_{}"


def session_url(entries: list[dict[str, Any]]) -> str:
    """Return where this session can be opened online, or '' when it was never bridged."""
    for entry in entries:
        if entry.get("type") != "bridge-session":
            continue
        bridge_id = entry.get("bridgeSessionId")
        if isinstance(bridge_id, str) and bridge_id.startswith(_BRIDGE_ID_PREFIX):
            suffix = bridge_id.removeprefix(_BRIDGE_ID_PREFIX)
            if suffix:
                return _SESSION_URL.format(suffix)
    return ""


def session_start(entries: list[dict[str, Any]]) -> str:
    """Return the timestamp of the first entry that carries one, or '' when none does.

    Read from every entry rather than the window since the last manual sweep, so a
    session swept twice is named for when it began both times.
    """
    for entry in entries:
        stamp = entry.get("timestamp")
        if isinstance(stamp, str) and stamp:
            return stamp
    return ""


def opening_folder(entries: list[dict[str, Any]]) -> str:
    """Return the folder the session was opened in, or '' when no entry carries one.

    A session can change folder while it runs, and the hook that ends it is given only the
    last one.
    """
    for entry in entries:
        folder = entry.get("cwd")
        if isinstance(folder, str) and folder:
            return folder
    return ""


def is_headless_session(entries: list[dict[str, Any]]) -> bool:
    """Return whether every entry came from `claude -p`, whose result goes back to its caller.

    One entry from another entrypoint means a person continued the session, so it
    is a conversation of theirs.
    """
    entrypoints = {entry["entrypoint"] for entry in entries if entry.get("entrypoint")}
    return entrypoints == {HEADLESS_ENTRYPOINT}


def _is_compact_summary(entry: dict[str, Any]) -> bool:
    """Return whether an entry is the summary Claude Code writes when it compacts.

    It is recorded as a user message, though no person wrote it.
    """
    return bool(entry.get("isCompactSummary"))


def _opens_turn(entry: dict[str, Any]) -> bool:
    """Return whether an entry is something the user sent, which starts a new turn.

    A skill's expanded prompt is a meta entry, a tool result is the agent's own turn
    continuing, and a compaction can land inside a turn, so none of them counts. An
    interruption is recorded as user text and does.
    """
    if entry.get("type") != "user" or entry.get("isMeta") or _is_compact_summary(entry):
        return False
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return True
    return isinstance(content, list) and any(
        isinstance(block, dict) and block.get("type") == "text" for block in content
    )


def _tool_results(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the tool_result blocks of a user entry, else []."""
    if entry.get("type") != "user":
        return []
    message = entry.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return []
    return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]


def _check_runs(entry: dict[str, Any]) -> set[str]:
    """Return the ids of every Bash call in an assistant entry that runs the sweep check."""
    return {
        str(block.get("id"))
        for block in _assistant_content_blocks(entry)
        if isinstance(block, dict)
        and block.get("type") == "tool_use"
        and block.get("name") == "Bash"
        and SWEEP_CHECK_SCRIPT in str((block.get("input") or {}).get("command", ""))
    }


def _after_manual_sweep(entries: list[dict[str, Any]]) -> int:
    """Return the index just after the last finished manual sweep, or 0 with none.

    A manual sweep finished when, in a turn the user opened with
    `MANUAL_SWEEP_COMMAND`, the check script exited zero. Anchoring on the check
    script's success rather than on the command means a sweep that was interrupted
    or failed leaves the automatic sweep its whole window.
    """
    start = 0
    in_sweep = False
    check_ids: set[str] = set()
    for idx, entry in enumerate(entries):
        if _opens_turn(entry):
            name = _COMMAND_NAME.search(_entry_text(entry))
            in_sweep = name is not None and name.group(1).strip() == MANUAL_SWEEP_COMMAND
            check_ids.clear()
            continue
        if not in_sweep:
            continue
        check_ids |= _check_runs(entry)
        if any(
            block.get("tool_use_id") in check_ids and not block.get("is_error")
            for block in _tool_results(entry)
        ):
            start = idx + 1
    return start


def window_since_manual_sweep(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the entries no manual sweep has covered, across any compaction.

    The transcript keeps the messages from before a compaction, so the summary only
    repeats them and is dropped. A forked session can start with its parent's
    summary, which is kept because nothing else in the file records that work.
    """
    start = _after_manual_sweep(entries)
    conversation_began = next(
        (idx for idx in range(len(entries)) if _meaningful_message(entries, idx) is not None),
        len(entries),
    )
    return [
        entry
        for idx, entry in enumerate(entries[start:], start)
        if not (_is_compact_summary(entry) and idx > conversation_began)
    ]


def messages_before_last_compaction(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Return the unswept messages an agent has lost to compaction, as `meaningful_text` does.

    A manual sweep runs in the compacted session, where only a summary of these is
    left. Returns [] when no compaction follows the last finished manual sweep.
    """
    start = _after_manual_sweep(entries)
    last = max(
        (idx for idx in range(start, len(entries)) if _is_compact_summary(entries[idx])),
        default=0,
    )
    return meaningful_text(window_since_manual_sweep(entries[:last]))


def _assistant_content_blocks(entry: dict[str, Any]) -> list[Any]:
    """Return the `message.content` block list of an assistant entry, else [].

    Guards every assistant-turn reader: a non-assistant entry, a non-dict
    `message`, or a non-list `content` all yield [] so callers iterate without
    re-checking the entry shape.
    """
    if entry.get("type") != "assistant":
        return []
    message = entry.get("message")
    if not isinstance(message, dict):
        return []
    content = message.get("content")
    return content if isinstance(content, list) else []


def _entry_text(entry: dict[str, Any]) -> str:
    """Concatenate the text of every `text` block in one transcript entry.

    For assistant entries, walks the content block list and joins `text`-type
    blocks. For user entries whose content is a plain string, returns that
    string. Tool-result user lines (content is a list) and pure
    thinking/tool_use assistant lines (no text block) contribute nothing and
    return "".
    """
    entry_type = entry.get("type")
    if entry_type == "assistant":
        return "".join(
            block.get("text", "")
            for block in _assistant_content_blocks(entry)
            if isinstance(block, dict) and block.get("type") == "text"
        )
    if entry_type == "user":
        message = entry.get("message")
        if isinstance(message, dict):
            content = message.get("content")
            if isinstance(content, str):
                return content
    return ""


def _prompted_model(entries: list[dict[str, Any]], index: int) -> bool:
    """Return whether the slash command at `index` sent the model a prompt.

    A command that starts work (a skill, `/refactor`, `/security-review`) is
    followed by a meta user entry carrying its expanded prompt. One that manages
    Claude Code itself (`/plugin`, `/model`, `/clear`) runs locally and is
    followed by its stdout or a `local_command` system entry instead.
    """
    for entry in entries[index + 1 :]:
        entry_type = entry.get("type")
        if entry_type == "system":
            return False
        if entry_type == "user":
            message = entry.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            return bool(entry.get("isMeta")) and isinstance(content, list)
    return False


def find_transcript(session_id: str, *, env: Mapping[str, str]) -> str:
    """Return the path of a session's transcript, or '' when none is on disk.

    Claude Code files a transcript as `<config dir>/projects/<encoded cwd>/<id>.jsonl`.
    Searching every project folder for the id finds it without re-deriving the
    encoding, which is Claude Code's to change.
    """
    if not session_id or "/" in session_id:
        return ""
    config_dir = Path(env.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        found = sorted((config_dir / "projects").glob(f"*/{session_id}.jsonl"))
    except OSError:
        return ""
    return str(found[0]) if found else ""


def _typed_command(entry: dict[str, Any], text: str) -> dict[str, Any] | None:
    """Return a copy of a slash-command entry holding the line the user typed.

    The transcript records `/refactor site/*` as tagged markup, which the noise
    filter would drop whole, so a session driven by slash commands would
    measure as one where the user said nothing. Returns None when `text` is
    not a command invocation.
    """
    name = _COMMAND_NAME.search(text)
    if name is None:
        return None
    args = _COMMAND_ARGS.search(text)
    typed = f"{name.group(1).strip()} {args.group(1).strip() if args else ''}".strip()
    return {**entry, "message": {**entry["message"], "content": typed}}


def _has_noise(text: str) -> bool:
    """Return True if the text contains any NOISE_MARKERS substring."""
    return any(marker in text for marker in NOISE_MARKERS)


def _meaningful_message(entries: list[dict[str, Any]], index: int) -> dict[str, Any] | None:
    """Return the entry at `index` as the sweep reads it, or None when it is not conversation."""
    entry = entries[index]
    if entry.get("type") not in {"user", "assistant"} or entry.get("isSidechain"):
        return None
    text = _entry_text(entry)
    if not text.strip():
        return None
    # Claude Code puts a `<system-reminder>` block inside every summary it writes.
    if _is_compact_summary(entry):
        return entry
    if entry.get("type") == "user" and _prompted_model(entries, index):
        command = _typed_command(entry, text)
        if command is not None:
            return command
    return None if _has_noise(text) else entry


def meaningful_messages(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return user/assistant entries with non-empty text and no noise markers.

    Drops tool_result user lines (content is a list), pure-thinking/tool_use
    assistant lines (no text block), a subagent's own entries, and any entry whose text contains a
    NOISE_MARKERS substring, these are system injections, hook feedback, or
    skill scaffolding, not real conversation. A slash command that sent the
    model a prompt is kept, rewritten as the line the user typed; one that only
    managed Claude Code is dropped as noise. A compaction summary is kept, so
    `window_since_manual_sweep` decides which summaries a sweep reads.
    """
    messages = (_meaningful_message(entries, index) for index in range(len(entries)))
    return [message for message in messages if message is not None]


@dataclass(frozen=True, slots=True)
class Substance:
    """How much the human actually said in one window."""

    messages: int
    characters: int


def user_substance(entries: list[dict[str, Any]]) -> Substance:
    """Measure the human's half of a window, ignoring the agent's entirely.

    The gate needs to tell a session that went somewhere from one where the user
    typed "update my plugins" and left. Agent output is no evidence either way:
    a one-line instruction can draw thousands of words in reply, so counting
    both halves lets verbosity alone clear the bar. A compaction summary is
    recorded as a user message but is agent output too.
    """
    texts = [
        _entry_text(entry).strip()
        for entry in meaningful_messages(entries)
        if entry.get("type") == "user" and not _is_compact_summary(entry)
    ]
    return Substance(messages=len(texts), characters=sum(len(t) for t in texts))


def meaningful_text(entries: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Return `{"role", "text"}` for each meaningful user/assistant message.

    The prompt-ready view of the transcript: the human's messages and the
    agent's user-facing text only. `meaningful_messages` already strips noise,
    tool_result lines, and thinking/tool-only turns; reducing each surviving
    entry to its `_entry_text` then drops the thinking and tool_use blocks that
    still ride along inside a mixed assistant turn, so nothing but real
    conversation reaches the sweep.
    """
    return [
        {"role": str(entry.get("type", "")), "text": _entry_text(entry)}
        for entry in meaningful_messages(entries)
    ]
