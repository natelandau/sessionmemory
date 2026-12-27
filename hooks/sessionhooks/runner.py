"""The `claude -p` client for the headless sweep, plus its injectable seam.

`ClaudeRunner.run` builds the isolated environment (the recursion guard), the
restricted CLI args, runs the subprocess, parses its stream-json into a
structured `RunResult`, and never raises. `Sweep` depends on the `Runner`
protocol, so its tests pass a duck-typed fake and never spawn a real agent.
The deterministic helpers (`build_env`, `build_args`, `parse_stream_json`) are
module-level so they stay unit-testable without a subprocess.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from sessionhooks import log
from sessionhooks.config import DEFAULT_SWEEP_TIMEOUT

if TYPE_CHECKING:
    from collections.abc import Mapping

_log = log.logger("runner")

HEADLESS_ENV = "SESSIONMEMORY_HEADLESS"
# The log's title, handed to the model's environment because a model asked to type
# it rewrites it. `sessionmemory write-log` reads the same name; hooks import nothing from src.
LOG_TITLE_ENV = "SESSIONMEMORY_LOG_TITLE"
# A key reserved for the sweep, so its usage bills separately from the session's own login.
SWEEP_API_KEY_ENV = "SESSIONMEMORY_ANTHROPIC_API_KEY"
# Credentials `claude` ranks above ANTHROPIC_API_KEY, which would otherwise
# silently win over the sweep's own key.
OUTRANKING_AUTH_ENV = (
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_AUTH_TOKEN",
)
# Tools that alter a file. Only these produce a path the containment backstop
# may revert.
MUTATING_TOOLS = frozenset({"Write", "Edit", "MultiEdit", "NotebookEdit"})
DEFAULT_MODEL = "claude-sonnet-4-6"
# The vault CLI creates every note through Bash; the file tools read and refine them.
SWEEP_TOOLS = "Bash,Read,Edit,Write"
# What `claude` prints, before any model call, when its version has no such option.
SAFE_MODE_REJECTED = "unknown option '--safe-mode'"


@dataclass(frozen=True, slots=True)
class RunResult:
    """The structured outcome of one headless sweep run."""

    success: bool
    exit_code: int
    changed_files: list[str]
    text: str
    stderr: str
    # Whether the run used tokens, so repeating it costs money again.
    billed: bool = False


class Runner(Protocol):
    """The seam `Sweep` depends on: anything that runs a prompt and returns a result."""

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        """Run `prompt` in `cwd`, with `extra_env` added for this run, and return a result."""
        ...  # pragma: no cover - a Protocol stub body, never executed


def build_env(*, base: Mapping[str, str], extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """Build an isolated environment for the `claude -p` subprocess.

    Sets the headless guard so the spawned agent's own session hooks no-op, and
    drops CLAUDECODE / CLAUDE_CODE_ENTRYPOINT so the child is not treated as
    nested in the parent Claude Code process. A non-blank
    SESSIONMEMORY_ANTHROPIC_API_KEY becomes the child's ANTHROPIC_API_KEY, and
    the cloud-provider switches and bearer token `claude` ranks above that key are
    dropped so the sweep's key is the one used; without it the child
    authenticates exactly as the parent would. The sweep variable itself never
    reaches the child.

    Args:
        base: The environment to derive from, normally `os.environ`.
        extra: Variables to pin on top, for tooling the agent must be able to
            run whose configuration this process resolved rather than inherited.
    """
    env = dict(base)
    env[HEADLESS_ENV] = "1"
    env.pop("CLAUDECODE", None)
    env.pop("CLAUDE_CODE_ENTRYPOINT", None)
    if sweep_key := env.pop(SWEEP_API_KEY_ENV, "").strip():
        env["ANTHROPIC_API_KEY"] = sweep_key
        for name in OUTRANKING_AUTH_ENV:
            env.pop(name, None)
    if extra:
        env.update(extra)
    return env


def build_args(
    *, model: str, save_transcript: bool = True, reduced_startup: bool = True
) -> list[str]:
    """Construct the `claude -p` CLI args for the sweep.

    `--allowedTools` pre-approves rather than restricts, so with or without
    `reduced_startup` the agent reaches Bash, which it needs to run the vault CLI.

    Args:
        model: The model to run the sweep under.
        save_transcript: When False, add --no-session-persistence so the sweep's
            own session is not written to ~/.claude/projects. Defaults to True so
            the sweep's API-token usage stays auditable in the transcript.
        reduced_startup: Start without the person's CLAUDE.md files, plugins, skills,
            hooks, and MCP servers, and with only `SWEEP_TOOLS`, since every request
            in the run pays for what startup loads. False suits a `claude` that has
            no safe mode.
    """
    args = [
        "claude",
        "-p",
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--verbose",
        "--allowedTools",
        "Read,Write,Edit",
    ]
    if reduced_startup:
        # Never one without the other: outside safe mode, a restricted tool list drops the
        # tool that loads the rest on demand, and startup grows instead of shrinking.
        args += ["--safe-mode", "--tools", SWEEP_TOOLS]
    args.append("--dangerously-skip-permissions")
    if not save_transcript:
        args.append("--no-session-persistence")
    return args


def _extract_tool_entries(content: list[object]) -> list[dict[str, str]]:
    """Extract tool_use blocks from a stream-json message content array."""
    entries: list[dict[str, str]] = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "tool_use":
            continue
        tool_entry: dict[str, str] = {"tool": str(block.get("name", "unknown"))}
        tool_input = block.get("input")
        if isinstance(tool_input, dict):
            file_path = tool_input.get("file_path") or tool_input.get("path") or ""
            if file_path:
                tool_entry["file"] = str(file_path)
        entries.append(tool_entry)
    return entries


def changed_files(tools: list[dict[str, str]]) -> list[str]:
    """Return the paths the agent actually modified, ignoring the ones it only read.

    Read carries a `file_path` exactly as Write does, so a tool list filtered on
    the path alone reports reads as writes. The containment backstop reverts
    what this returns, and reverting a file the agent merely opened would delete
    it from the user's repository.
    """
    return [t["file"] for t in tools if "file" in t and t.get("tool") in MUTATING_TOOLS]


def parse_stream_json(stdout: str) -> tuple[list[dict[str, str]], str]:
    """Parse stream-json output into (tools_used, result_text).

    tools_used collects one dict per assistant `tool_use` block ({"tool": name}
    plus "file" when the input carries a file_path/path). result_text is the
    final `result` entry's text. Malformed lines are skipped.
    """
    tools_used: list[dict[str, str]] = []
    result_text = ""
    for line in stdout.strip().split("\n"):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(entry, dict):
            continue
        message = entry.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            tools_used.extend(_extract_tool_entries(content))
        if entry.get("type") == "result":
            r = entry.get("result", "")
            if isinstance(r, str) and r:
                result_text = r
    return tools_used, result_text


def reported_cost(stdout: str) -> float:
    """The dollars claude's final `result` entry says the run cost, or 0 when it names none."""
    for line in reversed(stdout.splitlines()):
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict) and entry.get("type") == "result":
            cost = entry.get("total_cost_usd")
            return float(cost) if isinstance(cost, int | float) else 0.0
    return 0.0


def partial_stream(output: bytes | str | None) -> str:
    """Reduce a killed run's captured stdout to its complete lines.

    A run cut off by its timeout may stop mid-line, and only a line followed by its
    newline is known to be whole, so the unterminated tail is dropped rather than
    risk misreading a fragment.
    """
    if not output:
        return ""
    text = output.decode("utf-8", errors="replace") if isinstance(output, bytes) else output
    return text[: text.rfind("\n") + 1]


class ClaudeRunner:
    """Runs `claude -p` for the sweep and returns a structured, never-raising result."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        timeout: int = DEFAULT_SWEEP_TIMEOUT,
        save_transcript: bool = True,
        extra_env: Mapping[str, str] | None = None,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.save_transcript = save_transcript
        self.extra_env = dict(extra_env) if extra_env else {}

    def _build_args(self, *, reduced_startup: bool = True) -> list[str]:
        """Build the CLI args for this runner's configured model and persistence."""
        return build_args(
            model=self.model,
            save_transcript=self.save_transcript,
            reduced_startup=reduced_startup,
        )

    def _execute(
        self, args: list[str], prompt: str, *, cwd: str, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        """Run `claude -p` once, raising whatever `subprocess.run` raises."""
        return subprocess.run(  # noqa: S603 - args are build_args, not user input
            args,
            input=prompt,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            cwd=cwd,
            env=env,
            check=False,
        )

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        """Execute `claude -p` and return a RunResult, never raising.

        `extra_env` is merged over the runner's own `extra_env` for this run only.

        A `claude` that has no safe mode rejects the option before it calls the model,
        so that one failure is repeated with the full startup. No other failure is,
        since a second run can cost money.

        Failures map to negative exit codes: timeout -2, claude-not-found -3,
        cwd-not-found -4, OSError -5, and `success` is False on each. A timed-out run
        still reports the files its partial output names, since a write it made before
        the kill must be checked like any other; every other failure reports none.
        """
        env = build_env(base=os.environ, extra={**self.extra_env, **(extra_env or {})})
        try:
            proc = self._execute(self._build_args(), prompt, cwd=cwd, env=env)
            if proc.returncode != 0 and SAFE_MODE_REJECTED in (proc.stderr or ""):
                _log.warning(
                    "claude has no --safe-mode, so this sweep starts with the full setup; "
                    "update Claude Code to make sweeps cheaper"
                )
                proc = self._execute(
                    self._build_args(reduced_startup=False), prompt, cwd=cwd, env=env
                )
        except subprocess.TimeoutExpired as exc:
            tools, _ = parse_stream_json(partial_stream(exc.stdout))
            return RunResult(
                success=False,
                exit_code=-2,
                changed_files=changed_files(tools),
                text="",
                stderr=f"timed out after {self.timeout}s",
                billed=True,
            )
        except FileNotFoundError as exc:
            # A missing cwd raises the same error as a missing binary, and the
            # directory is what the exception names in that case.
            if exc.filename == cwd:
                return RunResult(
                    success=False,
                    exit_code=-4,
                    changed_files=[],
                    text="",
                    stderr=f"working directory not found: {cwd}",
                )
            return RunResult(
                success=False,
                exit_code=-3,
                changed_files=[],
                text="",
                stderr="claude CLI not found",
            )
        except OSError as exc:
            return RunResult(
                success=False, exit_code=-5, changed_files=[], text="", stderr=f"OSError: {exc}"
            )
        tools, text = parse_stream_json(proc.stdout or "")
        return RunResult(
            success=proc.returncode == 0,
            exit_code=proc.returncode,
            changed_files=changed_files(tools),
            text=text,
            stderr=proc.stderr or "",
            billed=bool(tools) or reported_cost(proc.stdout or "") > 0,
        )
