"""Verify the headless claude runner seam.

`run()` never spawns a real `claude` process here: every case that exercises it
replaces `subprocess.run` with a controlled fake, so the try/except mapping and
the RunResult it builds are tested without an external dependency.
"""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from sessionhooks import runner as runner_mod  # ty: ignore[unresolved-import]
from sessionhooks.runner import (  # ty: ignore[unresolved-import]
    ClaudeRunner,
    RunResult,
    build_args,
    build_env,
    changed_files,
    parse_stream_json,
)

if TYPE_CHECKING:
    from collections.abc import Callable

# ---------------------------------------------------------------------------
# build_env (recursion guard + parent-process isolation)
# ---------------------------------------------------------------------------


def test_build_env_sets_headless_guard() -> None:
    """Verify build_env sets SESSIONMEMORY_HEADLESS=1 in the returned dict."""
    # Given an empty base / When building the env
    result = build_env(base={})
    # Then the headless guard is set
    assert result["SESSIONMEMORY_HEADLESS"] == "1"


def test_build_env_strips_parent_process_vars() -> None:
    """Verify build_env drops CLAUDECODE and CLAUDE_CODE_ENTRYPOINT but keeps the rest."""
    # Given a base carrying the parent Claude Code markers
    base = {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "HOME": "/home/user"}
    # When building the env
    result = build_env(base=base)
    # Then the markers are gone and unrelated keys survive
    assert "CLAUDECODE" not in result
    assert "CLAUDE_CODE_ENTRYPOINT" not in result
    assert result["HOME"] == "/home/user"


def test_build_env_pins_extra_variables_over_the_base() -> None:
    """Verify a resolved setting overrides whatever the parent environment carried."""
    # Given a base whose vault root points somewhere stale
    base = {"PROJECT_MEMORY_ROOT": "/stale", "HOME": "/home/user"}
    # When building the env with a resolved root pinned on top
    result = build_env(base=base, extra={"PROJECT_MEMORY_ROOT": "/resolved"})
    # Then the resolved value wins
    assert result["PROJECT_MEMORY_ROOT"] == "/resolved"
    assert result["HOME"] == "/home/user"


def test_build_env_prefers_the_sweep_api_key() -> None:
    """Verify a sweep-specific key replaces whatever ANTHROPIC_API_KEY the parent carried."""
    # Given a base carrying both a general key and a sweep key
    base = {"ANTHROPIC_API_KEY": "general", "SESSIONMEMORY_ANTHROPIC_API_KEY": "sweep"}
    # When building the env
    result = build_env(base=base)
    # Then the child authenticates with the sweep key and never sees the sweep variable
    assert result["ANTHROPIC_API_KEY"] == "sweep"
    assert "SESSIONMEMORY_ANTHROPIC_API_KEY" not in result


def test_build_env_drops_credentials_that_outrank_the_sweep_api_key() -> None:
    """Verify a bearer token or cloud-provider switch cannot silently win over the sweep key."""
    # Given a base whose credentials claude ranks above ANTHROPIC_API_KEY
    base = {
        "SESSIONMEMORY_ANTHROPIC_API_KEY": "sweep",
        "ANTHROPIC_AUTH_TOKEN": "bearer",
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "CLAUDE_CODE_USE_VERTEX": "1",
        "CLAUDE_CODE_USE_FOUNDRY": "1",
    }
    # When building the env
    result = build_env(base=base)
    # Then only the sweep key remains to authenticate with
    assert result["ANTHROPIC_API_KEY"] == "sweep"
    assert not (set(base) - {"SESSIONMEMORY_ANTHROPIC_API_KEY"}) & set(result)


@pytest.mark.parametrize(
    ("base", "expected"),
    [
        ({"ANTHROPIC_API_KEY": "general"}, "general"),
        ({"ANTHROPIC_API_KEY": "general", "SESSIONMEMORY_ANTHROPIC_API_KEY": ""}, "general"),
        ({"ANTHROPIC_API_KEY": "general", "SESSIONMEMORY_ANTHROPIC_API_KEY": "  "}, "general"),
        ({"SESSIONMEMORY_ANTHROPIC_API_KEY": ""}, None),
        ({}, None),
    ],
)
def test_build_env_without_a_sweep_api_key_leaves_auth_alone(
    base: dict[str, str], expected: str | None
) -> None:
    """Verify an unset or blank sweep key leaves the inherited credentials untouched."""
    # Given a base with no usable sweep key / When building the env
    result = build_env(base=base)
    # Then ANTHROPIC_API_KEY is whatever the parent had, or absent
    assert result.get("ANTHROPIC_API_KEY") == expected


def test_runner_carries_its_extra_env_into_the_subprocess_environment() -> None:
    """Verify the vault root the sweep resolved reaches the agent's own CLI calls."""
    # Given a runner constructed with a pinned vault root
    runner = ClaudeRunner(extra_env={"PROJECT_MEMORY_ROOT": "/v"})
    # When building the env it would hand the subprocess
    result = build_env(base={}, extra=runner.extra_env)
    # Then the root is present
    assert result["PROJECT_MEMORY_ROOT"] == "/v"


def test_run_passes_per_run_env_to_the_child(mocker) -> None:
    """Verify a per-run variable reaches the subprocess environment."""
    run = mocker.patch.object(
        runner_mod.subprocess,
        "run",
        autospec=True,
        return_value=subprocess.CompletedProcess([], 0, stdout="", stderr=""),
    )

    ClaudeRunner().run("p", cwd="/r", extra_env={"X": "1"})

    assert run.call_args.kwargs["env"]["X"] == "1"


def test_build_env_does_not_mutate_base() -> None:
    """Verify build_env never modifies the caller's base mapping."""
    # Given a base dict with both vars present
    base = {"CLAUDECODE": "1", "X": "y"}
    original = dict(base)
    # When building the env
    build_env(base=base)
    # Then the base mapping is unchanged
    assert base == original


# ---------------------------------------------------------------------------
# build_args
# ---------------------------------------------------------------------------


def test_build_args_restricts_tools_and_skips_permissions() -> None:
    """Verify build_args restricts tools, skips permissions, and streams json."""
    # Given a model / When building args
    args = build_args(model="claude-sonnet-5-6")
    # Then the safety-relevant flags are present
    assert args[args.index("--allowedTools") + 1] == "Read,Write,Edit"
    assert "--dangerously-skip-permissions" in args
    assert args[args.index("--output-format") + 1] == "stream-json"


def test_build_args_saves_transcript_by_default() -> None:
    """Verify build_args omits --no-session-persistence so the sweep session is saved."""
    # Given the default save_transcript / When building args
    args = build_args(model="claude-sonnet-5-6")
    # Then persistence is left on (the flag that disables it is absent)
    assert "--no-session-persistence" not in args


def test_build_args_disables_persistence_when_not_saving() -> None:
    """Verify save_transcript=False adds --no-session-persistence to discard the session."""
    # Given save_transcript disabled / When building args
    args = build_args(model="claude-sonnet-5-6", save_transcript=False)
    # Then the persistence-disabling flag is present
    assert "--no-session-persistence" in args


def test_runner_threads_save_transcript_into_args() -> None:
    """Verify ClaudeRunner passes its save_transcript setting through to the built args."""
    # Given a runner that should not save its transcript
    args = ClaudeRunner(model="m", save_transcript=False)._build_args()
    # Then the persistence-disabling flag is present
    assert "--no-session-persistence" in args


def test_build_args_pairs_safe_mode_with_the_tool_list() -> None:
    """Verify the two startup options appear together, since the tool list alone enlarges it."""
    reduced = build_args(model="m")
    full = build_args(model="m", reduced_startup=False)

    assert "--safe-mode" in reduced
    assert reduced[reduced.index("--tools") + 1] == "Bash,Read,Edit,Write"
    assert "--safe-mode" not in full
    assert "--tools" not in full


def test_build_args_model_reflects_argument() -> None:
    """Verify the --model flag reflects the model argument."""
    # Given a custom model / When building args
    args = build_args(model="claude-opus-4-5")
    # Then the model flag matches
    assert args[args.index("--model") + 1] == "claude-opus-4-5"


def test_runner_uses_its_model() -> None:
    """Verify ClaudeRunner threads its configured model into the built args."""
    # Given a runner configured with a model
    args = ClaudeRunner(model="claude-test-model")._build_args()
    # Then its args carry that model
    assert args[args.index("--model") + 1] == "claude-test-model"


# ---------------------------------------------------------------------------
# parse_stream_json -> RunResult fields
# ---------------------------------------------------------------------------


def _stream(file_path: str) -> str:
    """Build sample stream-json reporting a Write to file_path plus a result line."""
    lines = [
        json.dumps(
            {
                "type": "assistant",
                "message": {
                    "content": [
                        {"type": "tool_use", "name": "Write", "input": {"file_path": file_path}}
                    ]
                },
            }
        ),
        "",
        "not-json{{{",
        json.dumps({"type": "result", "result": "done"}),
    ]
    return "\n".join(lines)


def test_parse_stream_json_extracts_tool_and_result() -> None:
    """Verify parse_stream_json captures the written file and the final result text."""
    # Given sample stream-json output with one Write and a result
    tools, text = parse_stream_json(_stream("/home/u/out.md"))
    # Then the Write file and result text are recovered, junk lines skipped
    assert tools == [{"tool": "Write", "file": "/home/u/out.md"}]
    assert text == "done"


def test_parse_stream_json_path_fallback() -> None:
    """Verify parse_stream_json uses the 'path' input key when 'file_path' is absent."""
    # Given a tool_use block using 'path'
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "Read", "input": {"path": "/etc/hosts"}}]
            },
        }
    )
    # When parsing
    tools, _ = parse_stream_json(line)
    # Then the file key is set from 'path'
    assert tools[0]["file"] == "/etc/hosts"


def test_parse_stream_json_skips_junk() -> None:
    """Verify parse_stream_json returns empties on all-junk input without raising."""
    # Given only blank and malformed lines
    tools, text = parse_stream_json("\n\nnot-json{{{\n")
    # Then both outputs are empty
    assert tools == []
    assert text == ""


# ---------------------------------------------------------------------------
# RunResult is a structured value the sweep consumes
# ---------------------------------------------------------------------------


def test_run_result_holds_changed_files() -> None:
    """Verify RunResult exposes the structured fields Sweep reads."""
    # Given a constructed result
    result = RunResult(success=True, exit_code=0, changed_files=["a.md"], text="ok", stderr="")
    # Then its fields are accessible as a typed object
    assert result.changed_files == ["a.md"]
    assert result.success is True


def test_changed_files_excludes_a_file_the_agent_only_read() -> None:
    """Verify a read is never reported as a write, so the backstop cannot revert it."""
    # Given a run that read a repository file and wrote one note
    tools = [
        {"tool": "Read", "file": "/repo/src/main.py"},
        {"tool": "Write", "file": "/vault/projects/p/note.md"},
    ]
    # When collecting the files the agent changed
    result = changed_files(tools)
    # Then only the written note is reported
    assert result == ["/vault/projects/p/note.md"]


def test_changed_files_counts_every_mutating_tool() -> None:
    """Verify edits are reported alongside writes, so the backstop still sees them."""
    # Given a run that edited one note and wrote another
    tools = [
        {"tool": "Edit", "file": "/vault/a.md"},
        {"tool": "Write", "file": "/vault/b.md"},
    ]
    # When collecting the files the agent changed
    result = changed_files(tools)
    # Then both are reported
    assert result == ["/vault/a.md", "/vault/b.md"]


def test_changed_files_ignores_a_tool_entry_with_no_file() -> None:
    """Verify a tool call carrying no path contributes nothing rather than raising."""
    # Given a Bash call, which carries no file path
    tools = [{"tool": "Bash"}, {"tool": "Write", "file": "/vault/a.md"}]
    # When collecting the files the agent changed
    result = changed_files(tools)
    # Then only the write is reported
    assert result == ["/vault/a.md"]


# ---------------------------------------------------------------------------
# parse_stream_json: content-block and result-line edge cases
# ---------------------------------------------------------------------------


def test_parse_stream_json_skips_a_non_tool_use_content_block() -> None:
    """Verify a text content block alongside a tool_use is ignored, not misparsed."""
    # Given a content list mixing a text block with a tool_use block
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "text", "text": "thinking out loud"},
                    {"type": "tool_use", "name": "Read", "input": {"file_path": "/a.md"}},
                ]
            },
        }
    )
    # When parsing
    tools, _ = parse_stream_json(line)
    # Then only the tool_use block is recorded
    assert tools == [{"tool": "Read", "file": "/a.md"}]


def test_parse_stream_json_tool_use_without_an_input_dict() -> None:
    """Verify a tool_use with no input dict is recorded without a file key."""
    # Given a tool_use block with no "input" key
    line = json.dumps(
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}
    )
    # When parsing
    tools, _ = parse_stream_json(line)
    # Then the tool is recorded with no file key
    assert tools == [{"tool": "Bash"}]


def test_parse_stream_json_tool_use_input_with_no_file_path() -> None:
    """Verify a tool_use whose input names neither file_path nor path omits the file key."""
    # Given a tool_use whose input carries neither "file_path" nor "path"
    line = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]
            },
        }
    )
    # When parsing
    tools, _ = parse_stream_json(line)
    # Then the tool is recorded with no file key
    assert tools == [{"tool": "Bash"}]


def test_parse_stream_json_skips_a_json_line_that_is_not_an_object() -> None:
    """Verify a line that parses to something other than a JSON object is skipped."""
    # Given a line that parses to a JSON array, followed by a valid result line
    lines = "\n".join(["[1, 2, 3]", json.dumps({"type": "result", "result": "ok"})])
    # When parsing
    tools, text = parse_stream_json(lines)
    # Then the non-object line is skipped and the result line still lands
    assert tools == []
    assert text == "ok"


def test_parse_stream_json_ignores_an_empty_result_string() -> None:
    """Verify an empty result value is not adopted as the final text."""
    # Given a result entry whose "result" value is an empty string
    lines = "\n".join(
        [
            json.dumps({"type": "result", "result": ""}),
            json.dumps({"type": "assistant", "message": {"content": []}}),
        ]
    )
    # When parsing / Then the empty result is not adopted as the final text
    _, text = parse_stream_json(lines)
    assert text == ""


# ---------------------------------------------------------------------------
# ClaudeRunner.run: the try/except mapping, with subprocess.run replaced
# ---------------------------------------------------------------------------


def test_run_maps_a_timeout_to_a_negative_exit_code(monkeypatch) -> None:
    """Verify a subprocess timeout is reported as a structured failure, not raised."""
    calls: list[object] = []

    # Given subprocess.run replaced with one that always times out
    def _raise(*args, **_kwargs) -> None:
        calls.append(args)
        raise subprocess.TimeoutExpired(cmd=["claude"], timeout=180)

    monkeypatch.setattr(runner_mod.subprocess, "run", _raise)

    # When running the prompt
    result = ClaudeRunner(timeout=180).run("prompt", cwd="/repo")

    # Then the timeout is reported as a structured failure, not raised
    assert result.success is False
    assert result.exit_code == -2
    assert result.changed_files == []
    assert "timed out" in result.stderr
    assert result.billed is True
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("stdout", "billed"),
    [
        pytest.param('{"type": "result", "total_cost_usd": 0}', False, id="rejected key"),
        pytest.param('{"type": "result", "total_cost_usd": 0.12}', True, id="tokens used"),
        pytest.param(_stream("a.md"), True, id="tool used, no cost reported"),
        pytest.param("", False, id="no output"),
    ],
)
def test_run_reports_whether_it_was_billed(monkeypatch, stdout: str, billed: bool) -> None:
    """Verify a failure that used tokens can be told from one that never reached the model."""

    def _fail(*_args, **_kwargs) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args=[], returncode=1, stdout=stdout, stderr="")

    monkeypatch.setattr(runner_mod.subprocess, "run", _fail)
    assert ClaudeRunner().run("p", cwd="/").billed is billed


def test_run_maps_a_missing_claude_binary_to_a_negative_exit_code(monkeypatch) -> None:
    """Verify a missing `claude` executable is reported as a structured failure, not raised."""
    # Given subprocess.run replaced with one that raises FileNotFoundError
    monkeypatch.setattr(
        runner_mod.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError)
    )

    # When running the prompt
    result = ClaudeRunner().run("prompt", cwd="/repo")

    # Then the missing binary is reported as a structured failure, not raised
    assert result.success is False
    assert result.exit_code == -3
    assert "not found" in result.stderr


def test_run_maps_an_os_error_to_a_negative_exit_code(monkeypatch) -> None:
    """Verify any other OSError is reported as a structured failure, not raised."""
    # Given subprocess.run replaced with one that raises a generic OSError
    monkeypatch.setattr(
        runner_mod.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(OSError("no proc"))
    )

    # When running the prompt
    result = ClaudeRunner().run("prompt", cwd="/repo")

    # Then the error is reported as a structured failure, not raised
    assert result.success is False
    assert result.exit_code == -5
    assert "no proc" in result.stderr


def test_run_builds_a_result_from_a_successful_subprocess(monkeypatch) -> None:
    """Verify a clean run parses stream-json into tools_used and the final text."""
    # Given subprocess.run replaced with one returning stream-json for a clean run
    stdout = _stream("/vault/note.md")

    def _fake_run(*_args, **_kwargs) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(args=["claude"], returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(runner_mod.subprocess, "run", _fake_run)

    # When running the prompt
    result = ClaudeRunner().run("prompt", cwd="/repo")

    # Then the stream-json output is parsed into a successful RunResult
    assert result.success is True
    assert result.exit_code == 0
    assert result.changed_files == ["/vault/note.md"]
    assert result.text == "done"
    assert result.stderr == ""


def test_run_names_a_missing_working_directory_rather_than_the_binary(monkeypatch) -> None:
    """Verify a missing cwd is reported as such, since Python raises the same error for both."""

    # Given subprocess.run replaced with one that fails the way a missing cwd does
    def _raise(*_args, **kwargs) -> None:
        raise FileNotFoundError(2, "No such file or directory", kwargs["cwd"])

    monkeypatch.setattr(runner_mod.subprocess, "run", _raise)

    # When running the prompt in a directory that does not exist
    result = ClaudeRunner().run("prompt", cwd="/vault/projects/gone")

    # Then the failure names the directory, not the claude binary
    assert result.success is False
    assert result.exit_code == -4
    assert "/vault/projects/gone" in result.stderr
    assert "claude" not in result.stderr


def test_run_repeats_without_safe_mode_when_claude_rejects_it(monkeypatch, caplog) -> None:
    """Verify an older claude still sweeps, with its full setup, and the log says why."""
    calls: list[tuple[list[str], dict[str, object]]] = []

    def _reject_safe_mode(args: list[str], **kwargs: object) -> subprocess.CompletedProcess:
        calls.append((args, kwargs))
        if "--safe-mode" in args:
            return subprocess.CompletedProcess(
                args=args, returncode=1, stdout="", stderr="error: unknown option '--safe-mode'\n"
            )
        return subprocess.CompletedProcess(
            args=args, returncode=0, stdout=_stream("/vault/note.md"), stderr=""
        )

    monkeypatch.setattr(runner_mod.subprocess, "run", _reject_safe_mode)

    with caplog.at_level("WARNING", logger="sessionmemory"):
        result = ClaudeRunner().run("prompt", cwd="/repo")

    assert result.success is True
    assert result.changed_files == ["/vault/note.md"]
    assert len(calls) == 2
    (_, first), (second_args, second) = calls
    assert "--safe-mode" not in second_args
    assert "--tools" not in second_args
    assert second == first
    assert [r.levelname for r in caplog.records if "--safe-mode" in r.getMessage()] == ["WARNING"]


@pytest.mark.parametrize(
    "stderr", ["error: unknown option '--other'", "API Error: spend limit reached", ""]
)
def test_run_never_repeats_another_failure(monkeypatch, stderr: str) -> None:
    """Verify any other failure is reported once, since a second run can cost money."""
    calls: list[list[str]] = []

    def _fail(args: list[str], **_kwargs: object) -> subprocess.CompletedProcess:
        calls.append(args)
        return subprocess.CompletedProcess(args=args, returncode=1, stdout="", stderr=stderr)

    monkeypatch.setattr(runner_mod.subprocess, "run", _fail)

    result = ClaudeRunner().run("prompt", cwd="/repo")

    assert result.success is False
    assert len(calls) == 1


def _raise_timeout_with(output: bytes | str | None) -> Callable[..., None]:
    """Build a fake subprocess.run that times out after printing `output`."""

    def _raise(*_args, **_kwargs) -> None:
        raise subprocess.TimeoutExpired(cmd=["claude"], timeout=180, output=output)

    return _raise


@pytest.mark.parametrize("encode", [False, True])
def test_run_timeout_reports_writes_from_partial_output(monkeypatch, encode: bool) -> None:
    """Verify a timed-out run still names the files its partial stream-json wrote."""
    # Given a run that wrote outside the project and then timed out, as bytes or str
    partial = _stream("/elsewhere/escaped.md") + "\n"
    output = partial.encode() if encode else partial
    monkeypatch.setattr(runner_mod.subprocess, "run", _raise_timeout_with(output))

    # When running the prompt
    result = ClaudeRunner(timeout=180).run("prompt", cwd="/repo")

    # Then the write is reported so containment can revert it
    assert result.exit_code == -2
    assert result.success is False
    assert result.changed_files == ["/elsewhere/escaped.md"]


@pytest.mark.parametrize("output", [None, b"", ""], ids=["none", "bytes", "str"])
def test_run_timeout_without_output_reports_no_writes(monkeypatch, output) -> None:
    """Verify a timed-out run with no captured output reports no changed files."""
    # Given a run that timed out before printing anything
    monkeypatch.setattr(runner_mod.subprocess, "run", _raise_timeout_with(output))

    # When running the prompt
    result = ClaudeRunner(timeout=180).run("prompt", cwd="/repo")

    # Then nothing is reported and nothing raises
    assert result.exit_code == -2
    assert result.changed_files == []


def test_run_timeout_ignores_a_truncated_final_line(monkeypatch) -> None:
    """Verify a final stream-json line cut off mid-write is ignored, not misread."""
    # Given a complete Write line followed by a second line cut off mid-object
    complete = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "Write", "input": {"file_path": "/a.md"}}]
            },
        }
    )
    cut = json.dumps(
        {
            "type": "assistant",
            "message": {
                "content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "/b.md"}}]
            },
        }
    )[:-3]
    monkeypatch.setattr(runner_mod.subprocess, "run", _raise_timeout_with(f"{complete}\n{cut}"))

    # When running the prompt
    result = ClaudeRunner(timeout=180).run("prompt", cwd="/repo")

    # Then only the complete line's write is reported
    assert result.changed_files == ["/a.md"]


def test_partial_stream_drops_an_unterminated_last_line() -> None:
    """Verify partial output that does not end in a newline loses its last line."""
    # Given a complete line, then a final line that happens to parse but has no newline
    text = '{"type": "result", "result": "one"}\n{"type": "result", "result": "two"}'

    # When reducing it to whole lines
    whole = runner_mod.partial_stream(text)

    # Then the unterminated line is gone
    assert whole == '{"type": "result", "result": "one"}\n'
