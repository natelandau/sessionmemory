"""Verify transcript reading, windowing, and noise filtering for the sweep."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from sessionhooks import transcript  # ty: ignore[unresolved-import]

from tests.plugin._transcript_factory import compaction as _compaction
from tests.plugin._transcript_factory import user as _user

if TYPE_CHECKING:
    from pathlib import Path


def _assistant(text: str, msg_id: str = "msg_a") -> dict:
    """Build an assistant entry with a single text block."""
    return {
        "type": "assistant",
        "message": {"id": msg_id, "role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def _tool_result_user() -> dict:
    """Build a user entry whose content is a list of tool_result blocks (not human text)."""
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": "ok"}],
        },
    }


def _thinking_assistant() -> dict:
    """Build an assistant entry containing only a thinking block (no text)."""
    return {
        "type": "assistant",
        "message": {
            "id": "msg_think",
            "role": "assistant",
            "content": [{"type": "thinking", "thinking": "reasoning here"}],
        },
    }


# ---------------------------------------------------------------------------
# window_since_manual_sweep
# ---------------------------------------------------------------------------


def test_window_no_boundary_returns_all() -> None:
    """Verify all entries are returned when no manual sweep finished."""
    # Given entries with no manual sweep
    entries = [_user("hello"), _assistant("hi"), _user("bye")]
    # When windowing
    result = transcript.window_since_manual_sweep(entries)
    # Then all entries are returned unchanged
    assert result == entries


def _invoke(command: str) -> dict:
    """Build the user entry Claude Code records when a slash command is typed."""
    return _user(
        f"<command-message>{command[1:]}</command-message>\n<command-name>{command}</command-name>"
    )


def _skill_prompt() -> dict:
    """Build the meta user entry carrying a skill's expanded prompt."""
    return {
        "type": "user",
        "isMeta": True,
        "message": {
            "role": "user",
            "content": [{"type": "text", "text": "Base directory for this skill: /x"}],
        },
    }


def _bash(command: str, tool_id: str) -> dict:
    """Build an assistant entry that runs one Bash command."""
    return {
        "type": "assistant",
        "message": {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": command}}
            ],
        },
    }


def _result(tool_id: str, *, error: bool = False) -> dict:
    """Build the user entry carrying one tool's result."""
    return {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": tool_id, "content": "ok", "is_error": error}
            ],
        },
    }


_CHECK = "/plugin/hooks/sweep-check.py"


def _manual_sweep(*, error: bool = False, command: str = "/sessionmemory:sweep") -> list[dict]:
    """Build a whole manual sweep turn ending in the check script."""
    return [
        _invoke(command),
        _skill_prompt(),
        _bash("/plugin/hooks/sweep-prompt.py", "tu_prompt"),
        _result("tu_prompt"),
        _bash(_CHECK, "tu_check"),
        _result("tu_check", error=error),
        _assistant("Recorded two learnings."),
    ]


def test_window_since_manual_sweep_starts_after_a_completed_manual_sweep() -> None:
    """Verify a manual sweep whose check script succeeded ends the window before it."""
    # Given work, a completed manual sweep, then more work
    tail = [_user("one more thing"), _assistant("done")]
    entries = [_user("earlier work"), _assistant("ok"), *_manual_sweep(), *tail]

    # When windowing
    result = transcript.window_since_manual_sweep(entries)

    # Then only the sweep's closing reply and the later work remain
    assert result == [_assistant("Recorded two learnings."), *tail]


def test_window_since_manual_sweep_ignores_a_failed_check() -> None:
    """Verify a manual sweep whose check script failed is not a boundary."""
    # Given a manual sweep whose check exited non-zero
    entries = [_user("earlier work"), *_manual_sweep(error=True)]

    # When windowing / Then nothing is dropped
    assert transcript.window_since_manual_sweep(entries) == entries


def test_window_since_manual_sweep_ignores_an_interrupted_sweep() -> None:
    """Verify a manual sweep that never ran its check script is not a boundary."""
    # Given a sweep turn cut off before the check ran
    entries = [_user("earlier work"), *_manual_sweep()[:4], _user("[Request interrupted by user]")]

    # When windowing / Then nothing is dropped
    assert transcript.window_since_manual_sweep(entries) == entries


def test_window_since_manual_sweep_ignores_a_check_outside_a_sweep_turn() -> None:
    """Verify the check script run without the sweep command is not a boundary."""
    # Given the check script run in an ordinary turn
    entries = [_user("run the sweep check"), _bash(_CHECK, "tu_check"), _result("tu_check")]

    # When windowing / Then nothing is dropped
    assert transcript.window_since_manual_sweep(entries) == entries


def test_window_since_manual_sweep_ignores_another_skill() -> None:
    """Verify a different skill's turn is not a boundary, even one running the check."""
    # Given another skill's turn that runs the same script
    entries = [_user("earlier work"), *_manual_sweep(command="/sessionmemory:review")]

    # When windowing / Then nothing is dropped
    assert transcript.window_since_manual_sweep(entries) == entries


def test_window_since_manual_sweep_ends_the_sweep_turn_at_the_next_prompt() -> None:
    """Verify a check run in the turn after the sweep's is not a boundary."""
    # Given a sweep turn with no check, then a new prompt whose turn runs one
    entries = [
        *_manual_sweep()[:4],
        _user("now something else"),
        _bash(_CHECK, "tu_check"),
        _result("tu_check"),
    ]

    # When windowing / Then nothing is dropped
    assert transcript.window_since_manual_sweep(entries) == entries


def test_window_spans_a_compaction_without_its_summary() -> None:
    """Verify the messages on both sides of a compaction are kept and its summary is not."""
    # Given a conversation compacted in the middle
    entries = [_user("before"), *_compaction(), _user("after")]

    # When windowing
    result = transcript.meaningful_messages(transcript.window_since_manual_sweep(entries))

    # Then only the real messages remain
    assert result == [_user("before"), _user("after")]


def test_window_keeps_only_the_summary_a_session_starts_with() -> None:
    """Verify a fork keeps its parent's summary, the only record of the earlier work."""
    # Given a fork that starts with a summary and later compacts itself
    entries = [*_compaction("parent work"), _user("forked"), *_compaction("again"), _user("later")]

    # When windowing
    texts = transcript.meaningful_text(transcript.window_since_manual_sweep(entries))

    # Then the first summary stays and the second goes
    assert [t["text"].split("\n")[0] for t in texts] == ["parent work", "forked", "later"]


@pytest.mark.parametrize("compacted", ["before", "during", "after"])
def test_window_starts_after_a_manual_sweep_beside_a_compaction(compacted: str) -> None:
    """Verify a finished manual sweep bounds the window wherever a compaction falls."""
    # Given a manual sweep with a compaction before, inside, or after its turn
    turn = _manual_sweep()
    if compacted == "during":
        turn = [*turn[:4], *_compaction(), *turn[4:]]
    entries = [
        _user("earlier"),
        *(_compaction() if compacted == "before" else []),
        *turn,
        *(_compaction() if compacted == "after" else []),
        _user("later"),
    ]

    # When windowing
    result = transcript.meaningful_messages(transcript.window_since_manual_sweep(entries))

    # Then only what followed the sweep's check remains
    assert result == [_assistant("Recorded two learnings."), _user("later")]


@pytest.mark.parametrize(
    ("entries", "expected"),
    [
        pytest.param([_user("a"), _user("b")], [], id="no compaction"),
        pytest.param([_user("a"), *_compaction(), _user("b")], ["a"], id="one"),
        pytest.param(
            [_user("a"), *_compaction(), _user("b"), *_compaction(), _user("c")],
            ["a", "b"],
            id="two",
        ),
        pytest.param(
            [_user("a"), *_manual_sweep(), _user("b"), *_compaction()],
            ["Recorded two learnings.", "b"],
            id="after a manual sweep",
        ),
        pytest.param(
            [_user("a"), *_compaction(), *_manual_sweep(), _user("b")],
            [],
            id="before a manual sweep",
        ),
        pytest.param([*_compaction("parent"), _user("a")], [], id="a fork's opening summary"),
    ],
)
def test_messages_before_last_compaction(entries: list[dict], expected: list[str]) -> None:
    """Verify only unswept messages the agent has lost to a compaction are returned."""
    result = transcript.messages_before_last_compaction(entries)

    assert [message["text"] for message in result] == expected


# ---------------------------------------------------------------------------
# meaningful_messages
# ---------------------------------------------------------------------------


def test_meaningful_passes_normal_exchange() -> None:
    """Verify a normal user/assistant exchange is kept intact."""
    # Given a simple user + assistant turn
    entries = [_user("Can you help?"), _assistant("Sure.")]
    # When filtering meaningful messages
    result = transcript.meaningful_messages(entries)
    # Then both entries are returned
    assert result == entries


@pytest.mark.parametrize(
    "noise_text",
    [
        "<system-reminder>content</system-reminder>",
        "Stop hook feedback: the model ignored the backlog",
        "<command-name>my-skill</command-name>",
        "<recall-memory>previous learnings</recall-memory>",
        "<local-command-caveat>something</local-command-caveat>",
        "<local-command-stdout>output</local-command-stdout>",
        "<command-message>run this</command-message>",
        "<command-args>--flag</command-args>",
        "<task-notification>task done</task-notification>",
        "SessionStart hook additional context: here",
        "Base directory for this skill: /foo",
    ],
)
def test_meaningful_filters_noise_markers(noise_text: str) -> None:
    """Verify entries whose text contains any NOISE_MARKER are excluded."""
    # Given a user entry with a noise marker in its text
    entries = [_user(noise_text)]
    # When filtering meaningful messages
    result = transcript.meaningful_messages(entries)
    # Then the noisy entry is excluded
    assert result == []


def test_meaningful_drops_tool_result_user() -> None:
    """Verify user entries whose content is a list (tool_result) are dropped."""
    # Given a tool-result user line / When filtering
    result = transcript.meaningful_messages([_tool_result_user()])
    # Then the tool-result entry is excluded (content is a list, not a string)
    assert result == []


def test_meaningful_drops_thinking_only_assistant() -> None:
    """Verify assistant entries with only a thinking block and no text are dropped."""
    # Given an assistant entry with a thinking block but no text block / When filtering
    result = transcript.meaningful_messages([_thinking_assistant()])
    # Then the pure-thinking entry is excluded
    assert result == []


def test_meaningful_drops_entries_that_are_neither_user_nor_assistant() -> None:
    """Verify a system-level entry type (e.g. compact_boundary) is dropped outright."""
    # Given a compact-boundary marker mixed with a real exchange
    entries = [{"type": "system", "subtype": "compact_boundary"}, _user("hello"), _assistant("hi")]
    # When filtering
    result = transcript.meaningful_messages(entries)
    # Then only the real exchange survives
    assert result == [_user("hello"), _assistant("hi")]


def test_meaningful_drops_a_sidechain_entry() -> None:
    """Verify a subagent's own messages never count as the main conversation."""
    # Given a subagent's prompt beside the user's message
    entries = [{**_user("subagent prompt"), "isSidechain": True}, _user("mine")]
    # When filtering
    result = transcript.meaningful_messages(entries)
    # Then only the user's message remains
    assert result == [_user("mine")]


def test_meaningful_mixed_noise_and_clean() -> None:
    """Verify noise entries are removed while clean entries are preserved."""
    # Given a mix of noisy and clean entries
    clean_user = _user("What time is it?")
    noisy_user = _user("<system-reminder>remember this</system-reminder>")
    clean_assistant = _assistant("It is noon.")
    noisy_assistant = _assistant("Stop hook feedback: ignored backlog")
    entries = [clean_user, noisy_user, clean_assistant, noisy_assistant]
    # When filtering
    result = transcript.meaningful_messages(entries)
    # Then only the two clean entries remain
    assert result == [clean_user, clean_assistant]


def _command(name: str, args: str = "") -> dict:
    return _user(
        f"<command-message>{name.lstrip('/')}</command-message>\n"
        f"<command-name>{name}</command-name>\n"
        f"<command-args>{args}</command-args>"
    )


def _expanded_prompt() -> dict:
    return {
        "type": "user",
        "isMeta": True,
        "message": {"role": "user", "content": [{"type": "text", "text": "# skill body"}]},
    }


def _local_stdout() -> dict:
    return _user("<local-command-stdout>Updated.</local-command-stdout>")


def test_meaningful_text_restores_a_prompting_slash_command_as_typed() -> None:
    """Verify a slash command that sent the model a prompt reads as the line the user typed."""
    # Given two commands whose expanded prompts reached the model
    entries = [
        _command("/refactor", "site/* and add a check"),
        {"type": "attachment"},
        _expanded_prompt(),
        _command("/pr"),
        _expanded_prompt(),
    ]
    # When extracting the prompt-ready view
    out = transcript.meaningful_text(entries)
    # Then each is the typed command line and the skill bodies stay out
    assert out == [
        {"role": "user", "text": "/refactor site/* and add a check"},
        {"role": "user", "text": "/pr"},
    ]


@pytest.mark.parametrize(
    "follower",
    [
        _local_stdout(),
        {"type": "system", "subtype": "local_command"},
        _user("an ordinary message"),
    ],
)
def test_meaningful_drops_a_slash_command_that_ran_locally(follower: dict) -> None:
    """Verify a command that managed Claude Code rather than prompting the model stays noise."""
    # Given a local command such as /plugin followed by anything but an expanded prompt
    entries = [_command("/plugin", "update sessionmemory"), follower]
    # When filtering meaningful messages
    result = transcript.meaningful_messages(entries)
    # Then the command itself is not kept
    assert all("plugin" not in transcript._entry_text(e) for e in result)


def test_meaningful_drops_a_slash_command_at_the_end_of_the_window() -> None:
    """Verify a command with nothing after it is not counted."""
    # Given a trailing command / When filtering
    result = transcript.meaningful_messages([_command("/clear")])
    # Then nothing is kept
    assert result == []


def test_user_substance_counts_a_prompting_slash_command_and_its_arguments() -> None:
    """Verify a slash command that started work counts as a human message by its typed line."""
    # Given a prompting command, a local one, and a plain message
    entries = [
        _command("/refactor", "site/*"),
        _expanded_prompt(),
        _command("/model"),
        _local_stdout(),
        _user("ship it"),
    ]
    # When measuring substance
    result = transcript.user_substance(entries)
    # Then only the prompting command and the plain message count
    assert result.messages == 2
    assert result.characters == len("/refactor site/*") + len("ship it")


def test_meaningful_drops_command_args_without_a_command_name() -> None:
    """Verify stray command markup with no command name stays noise."""
    # Given command arguments followed by an expanded prompt but no command name
    entries = [_user("<command-args>--flag</command-args>"), _expanded_prompt()]
    # When filtering
    result = transcript.meaningful_messages(entries)
    # Then it is excluded
    assert result == []


# ---------------------------------------------------------------------------
# meaningful_text (prompt-ready role + text view)
# ---------------------------------------------------------------------------


def test_meaningful_text_keeps_only_user_and_agent_text() -> None:
    """Verify meaningful_text returns role+text for human and agent-visible messages only."""
    # Given a window mixing a user message and a rich assistant turn
    user = _user("How do I do X?")
    assistant = {
        "type": "assistant",
        "message": {
            "content": [
                {"type": "thinking", "thinking": "PRIVATE reasoning"},
                {"type": "text", "text": "Do it like this."},
                {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}},
            ]
        },
    }
    entries = [
        user,
        assistant,
        _tool_result_user(),
        _user("<system-reminder>noise</system-reminder>"),
    ]

    # When extracting the prompt-ready view
    out = transcript.meaningful_text(entries)

    # Then only the human text and the agent's user-facing text survive
    assert out == [
        {"role": "user", "text": "How do I do X?"},
        {"role": "assistant", "text": "Do it like this."},
    ]


def test_meaningful_text_empty_window_returns_empty() -> None:
    """Verify a window with no real messages yields an empty list."""
    # Given only tool noise and a thinking-only turn / When extracting
    out = transcript.meaningful_text([_tool_result_user(), _thinking_assistant()])
    # Then nothing is produced
    assert out == []


# ---------------------------------------------------------------------------
# read_entries
# ---------------------------------------------------------------------------


def test_read_entries_parses_jsonl(tmp_path: Path) -> None:
    """Verify read_entries parses a well-formed JSONL file into a list of dicts."""
    # Given a JSONL file with two entries
    f = tmp_path / "t.jsonl"
    e1, e2 = _user("hello"), _assistant("world")
    f.write_text(json.dumps(e1) + "\n" + json.dumps(e2) + "\n", encoding="utf-8")
    # When reading
    result = transcript.read_entries(str(f))
    # Then both entries are returned
    assert result == [e1, e2]


def test_read_entries_missing_file_returns_empty(tmp_path: Path) -> None:
    """Verify read_entries returns [] rather than raising when the file is absent."""
    # Given a path that does not exist / When reading
    result = transcript.read_entries(str(tmp_path / "nope.jsonl"))
    # Then an empty list is returned (fail-open)
    assert result == []


def test_read_entries_skips_blank_and_invalid_lines(tmp_path: Path) -> None:
    """Verify malformed or blank JSONL lines are skipped without error."""
    # Given a file with a valid entry, a blank line, a non-JSON line, and a JSON array
    f = tmp_path / "t.jsonl"
    good = _user("valid")
    f.write_text(json.dumps(good) + "\n\nnot json\n" + '["array not dict"]\n', encoding="utf-8")
    # When reading
    result = transcript.read_entries(str(f))
    # Then only the valid dict entry is returned
    assert result == [good]


def test_user_substance_counts_only_the_humans_messages() -> None:
    """Verify assistant verbosity never contributes to the human's substance."""
    # Given one short human message answered by a very long agent turn
    entries = [_user("hi"), _assistant("x" * 5000)]
    # When measuring substance
    result = transcript.user_substance(entries)
    # Then only the human's message is counted
    assert result.messages == 1
    assert result.characters == 2


def test_user_substance_ignores_a_compaction_summary() -> None:
    """Verify a summary the agent wrote never clears a floor set on the person's words."""
    # Given a fork that starts with a long summary and one short message
    entries = [*_compaction("parent work " * 50), _user("go on")]

    # When measuring
    result = transcript.user_substance(entries)

    # Then only the typed message counts
    assert result == transcript.Substance(messages=1, characters=len("go on"))


def test_user_substance_sums_characters_across_messages() -> None:
    """Verify substance accumulates over every human message in the window."""
    # Given three human messages interleaved with agent replies
    entries = [_user("abc"), _assistant("ok"), _user("de"), _assistant("ok"), _user("f")]
    # When measuring substance
    result = transcript.user_substance(entries)
    # Then the count and character total cover all three
    assert result.messages == 3
    assert result.characters == 6


def test_user_substance_ignores_noise_and_whitespace() -> None:
    """Verify system injections and blank turns never inflate a session's substance."""
    # Given a window whose only human content is noise plus whitespace
    entries = [
        _user("<system-reminder>injected</system-reminder>"),
        _user("   "),
        _user(" real "),
    ]
    # When measuring substance
    result = transcript.user_substance(entries)
    # Then only the real message counts, measured on its stripped text
    assert result.messages == 1
    assert result.characters == 4


def test_user_substance_empty_window_is_zero() -> None:
    """Verify an empty window measures as zero rather than raising."""
    # Given no entries / When measuring substance
    result = transcript.user_substance([])
    # Then both counters are zero
    assert result.messages == 0
    assert result.characters == 0


# ---------------------------------------------------------------------------
# Private guard clauses (never reached through the public entry points, since
# every caller already filters by entry type before reaching these helpers)
# ---------------------------------------------------------------------------


def test_assistant_content_blocks_empty_for_a_non_assistant_entry() -> None:
    """Verify a non-assistant entry contributes no content blocks."""
    # Given a user entry / When reading its assistant content blocks
    entry = {"type": "user", "message": {"content": []}}
    # Then none are returned
    assert transcript._assistant_content_blocks(entry) == []


def test_assistant_content_blocks_empty_when_message_is_not_a_dict() -> None:
    """Verify a malformed assistant entry with a non-dict message yields no blocks."""
    # Given an assistant entry whose message is not a dict
    # When reading its content blocks / Then none are returned
    entry = {"type": "assistant", "message": "not-a-dict"}
    assert transcript._assistant_content_blocks(entry) == []


def test_entry_text_empty_for_an_entry_type_that_is_neither_user_nor_assistant() -> None:
    """Verify an entry of some other type yields empty text."""
    # Given an entry whose type is neither "user" nor "assistant"
    # When reading its text / Then it is empty
    entry = {"type": "system", "message": {"content": "x"}}
    assert transcript._entry_text(entry) == ""


def test_entry_text_empty_when_user_message_is_not_a_dict() -> None:
    """Verify a user entry with a malformed (non-dict) message yields empty text."""
    # Given a user entry whose message is not a dict
    # When reading its text / Then it is empty
    entry = {"type": "user", "message": "not-a-dict"}
    assert transcript._entry_text(entry) == ""


def test_session_url_is_built_from_the_bridge_entry() -> None:
    """Verify a bridged session's online link is derived from its bridge id."""
    entries = [
        {"type": "mode", "mode": "normal"},
        {"type": "bridge-session", "bridgeSessionId": "cse_01ABCdef"},
    ]

    assert transcript.session_url(entries) == "https://claude.ai/code/session_01ABCdef"


def test_session_url_is_empty_without_a_bridge_entry() -> None:
    """Verify a session that was never bridged yields no link rather than a guess."""
    assert transcript.session_url([{"type": "mode", "mode": "normal"}]) == ""


@pytest.mark.parametrize("bridge_id", ["", "bogus_01ABC", "cse_", 42, None])
def test_session_url_rejects_a_bridge_id_of_the_wrong_shape(bridge_id: object) -> None:
    """Verify an id that is not `cse_<id>` yields no link, since a wrong link is worse than none."""
    entries = [{"type": "bridge-session", "bridgeSessionId": bridge_id}]

    assert transcript.session_url(entries) == ""


def test_session_start_is_the_first_timestamped_entry() -> None:
    """Verify the session's start is the earliest entry that carries a timestamp."""
    entries = [
        {"type": "mode", "mode": "normal"},
        {"type": "user", "timestamp": "2026-09-03T17:53:10.187Z"},
        {"type": "assistant", "timestamp": "2026-09-03T17:54:00.000Z"},
    ]

    assert transcript.session_start(entries) == "2026-09-03T17:53:10.187Z"


@pytest.mark.parametrize("stamp", ["", 42, None])
def test_session_start_skips_a_timestamp_of_the_wrong_shape(stamp: object) -> None:
    """Verify an entry whose timestamp is not a non-empty string is passed over."""
    entries = [
        {"type": "user", "timestamp": stamp},
        {"type": "assistant", "timestamp": "2026-09-03T17:54:00.000Z"},
    ]

    assert transcript.session_start(entries) == "2026-09-03T17:54:00.000Z"


def test_session_start_is_empty_without_a_timestamp() -> None:
    """Verify a transcript with no timestamped entry yields nothing rather than a guess."""
    assert transcript.session_start([{"type": "mode", "mode": "normal"}]) == ""


# ---------------------------------------------------------------------------
# find_transcript
# ---------------------------------------------------------------------------


def test_find_transcript_searches_every_project_folder(tmp_path: Path) -> None:
    """Verify a session's transcript is found whichever project folder holds it."""
    # Given a transcript filed under one project folder of the config dir
    path = tmp_path / "projects" / "-Users-me-repo" / "sess-9.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("{}\n", encoding="utf-8")

    # When finding it by session id
    found = transcript.find_transcript("sess-9", env={"CLAUDE_CONFIG_DIR": str(tmp_path)})

    # Then its path is returned
    assert found == str(path)


@pytest.mark.parametrize("session_id", ["", "missing", "../escape"])
def test_find_transcript_returns_empty_when_absent(tmp_path: Path, session_id: str) -> None:
    """Verify an empty, unknown, or path-shaped session id finds nothing."""
    (tmp_path / "projects").mkdir()

    assert transcript.find_transcript(session_id, env={"CLAUDE_CONFIG_DIR": str(tmp_path)}) == ""
