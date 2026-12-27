"""The end-of-session memory sweep: gate, detach, run, validate, commit.

The gate runs inline in the SessionEnd hook: it resolves the transcript, windows it
since the last finished manual sweep, drops system/hook noise, and yields a SweepJob
only when the session clears every floor in `_shortfall`. The heavy `claude -p` pass
runs in a double-forked daemon that outlives session teardown. The daemon takes a
per-project `flock` before it runs, so a second sweep for the same project queues
behind the first rather than being dropped, and gives up after `queue_wait`.

The agent may write anywhere inside this project's vault folder and nowhere else.
The folder is hashed before and after the run, and `guard.WriteGuard` checks what
changed. A Bash write outside the project folder is caught by nothing here. Every
boundary fails open so a sweep never wedges the session.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sessionhooks import daemon, excluded_sessions, log, snapshot, transcript
from sessionhooks.config import SWEEP_ENABLED_ENV, SessionMemoryConfig, sweeps_off
from sessionhooks.failed_sweeps import FailedSweep, FailedSweeps, existing_folder
from sessionhooks.guard import Target, WriteGuard
from sessionhooks.locks import Lock, any_in_progress
from sessionhooks.runner import LOG_TITLE_ENV, ClaudeRunner
from sessionhooks.shape import is_debris
from sessionhooks.store import Store, git_safe_env
from sessionhooks.sync import sync_vault
from sessionhooks.vaultcli import (
    EXCLUDED_REASON,
    ROOT_ENV,
    UNREGISTERED_REASON,
    WORKER_CLI_TIMEOUT,
    VaultCLI,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from sessionhooks.runner import Runner, RunResult
    from sessionhooks.snapshot import Changes

_log = log.logger("sweep")

# A sweep queued behind another polls this often and gives up after `queue_wait`, so
# a worker wedged past its own timeout cannot hold a queue of sweeps forever.
QUEUE_POLL = 5.0
QUEUE_WAIT_FLOOR = 3600.0
# How many sweeps ahead of this one the wait covers, each allowed its timeout plus
# this much for the work around the model run.
QUEUED_SWEEPS = 4
SWEEP_OVERHEAD = 120
# With the worker's own sweep, no more than a queued sweep waits for.
RETRIES_PER_WORKER = QUEUED_SWEEPS - 1
_GIT_TIMEOUT = 10
# How much of a failed run's stderr the log keeps; enough to name the error, short
# enough that a runaway traceback never dominates the file.
STDERR_TAIL_CHARS = 500
# The head of the result text names the error claude reports; the stderr tail names a crash.
RESULT_TEXT_CHARS = 300
# The model emits this when it judges the session worth no memory at all. It is
# a diagnostic only: nothing reads it back, and a model that forgets it simply
# leaves a sweep that recorded nothing looking like any other quiet sweep.
NOTHING_TO_RECORD = "SESSIONMEMORY-NOTHING-TO-RECORD"
# About 125,000 tokens. With the instructions, a memory list of `MEMORY_LIST_ALLOWANCE`,
# and Claude Code's own prompt it still fits a 200,000-token model.
CONVERSATION_CHAR_LIMIT = 500_000
# The memory list is never cut, so what it holds past this comes off the conversation.
MEMORY_LIST_ALLOWANCE = 50_000
PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "sweep.md"
CRITERIA_PATH = Path(__file__).resolve().parent.parent / "prompts" / "_capture-criteria.md"
EARLIER_MESSAGES_PROMPT_PATH = PROMPT_PATH.with_name("_earlier-messages.md")


@dataclass(slots=True)
class SweepJob:
    """A gated, ready-to-run sweep over one session's windowed transcript."""

    window: list[dict[str, Any]]
    cwd: str
    session_id: str
    session_url: str = ""
    started: str = ""
    transcript_path: str = ""
    # Read when the session ends, since the next session to start overwrites it.
    base_commit: str = ""
    # The session's commits when they are already known, as for a retry.
    changes: str | None = None
    # Where the session started, which `cwd` no longer names once the session moves.
    opening_folder: str = ""


def _failure_text(result: RunResult) -> tuple[str, str]:
    """Why a run failed, each on one line: claude's own message, and the end of its stderr."""
    cause = " ".join((result.text or "").split())[:RESULT_TEXT_CHARS]
    tail = " ".join((result.stderr or "").split())[-STDERR_TAIL_CHARS:]
    return cause, tail


def queue_wait(config: SessionMemoryConfig) -> float:
    """How long a queued worker waits for the lock before giving up, in seconds.

    Long enough for several sweeps ahead of it to each run to their configured
    timeout, so raising the timeout cannot turn a queued sweep into a dropped one.
    """
    return max(QUEUE_WAIT_FLOOR, float(QUEUED_SWEEPS * (config.sweep_timeout + SWEEP_OVERHEAD)))


def newest_messages(
    messages: list[dict[str, str]], *, reserved_chars: int = 0
) -> list[dict[str, str]]:
    """Drop the oldest messages of a conversation too large for one model run.

    A prompt over the model's context fails the whole sweep, and the end of a session
    holds what it decided. The newest message is always kept. `reserved_chars` is how
    much of the limit another part of the prompt needs.
    """
    limit = max(0, CONVERSATION_CHAR_LIMIT - reserved_chars)
    size = 0
    kept = 0
    for message in reversed(messages):
        size += len(json.dumps(message, ensure_ascii=False))
        if kept and size > limit:
            break
        kept += 1
    dropped = len(messages) - kept
    if dropped:
        _log.warning(
            "sweep dropped the oldest %d of %d messages: conversation over %d characters",
            dropped,
            len(messages),
            limit,
        )
    return messages[dropped:]


def _transcript_text(window: list[dict[str, Any]], *, reserved_chars: int = 0) -> str:
    """Serialize the window's real conversation (role + text only) for the prompt.

    Only the human's messages and the agent's user-facing text are sent; the
    agent's thinking, its tool calls/results, and system/hook noise are dropped
    by `transcript.meaningful_text` since none of them are durable memory.
    """
    messages = newest_messages(transcript.meaningful_text(window), reserved_chars=reserved_chars)
    return json.dumps(messages, ensure_ascii=False)


def _git_context(cwd: str, *, timeout: int = 10) -> str:
    """Return recent commit subjects (project repo ground truth), or '' on failure."""
    try:
        proc = subprocess.run(
            ["git", "log", "--format=%h %s (%cr)", "-20"],  # noqa: S607
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            # Strip leaked git-location vars so `git log` reads the repo at `cwd`,
            # not whatever repo an ambient GIT_DIR names.
            env=git_safe_env(os.environ),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _log_moment(started: str) -> str:
    """When a session began, as local `YYYY-MM-DD HH:MM`: the whole of a log's title.

    The log already sits in its project's folder, so the title carries nothing but the
    moment, and the clock time is what keeps two sessions on one day from sharing a
    title and a filename. It is the session's start rather than the sweep's, so a
    second sweep of the same session renders the same title. A start that is missing
    or unreadable falls back to now, since a log titled for the wrong minute beats no
    log.
    """
    try:
        moment = datetime.fromisoformat(started) if started else datetime.now(UTC)
    except ValueError:
        moment = datetime.now(UTC)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M")


def _render_template(path: Path, *, manual: bool = False, **variables: str) -> str:
    """Read a template file, keep the passages for one kind of run, and fill its placeholders.

    A `<!-- headless -->` block is for the detached worker and a `<!-- manual -->`
    block for a sweep run in the user's own session. The other kind's blocks are
    dropped and the kept blocks' marker lines removed, so the worker's prompt reads
    exactly as it would with no markers at all.
    """
    keep, drop = ("manual", "headless") if manual else ("headless", "manual")
    content = path.read_text(encoding="utf-8")
    content = re.sub(rf"<!-- {drop} -->\n.*?<!-- /{drop} -->\n", "", content, flags=re.DOTALL)
    content = re.sub(rf"<!-- /?{keep} -->\n", "", content)
    for key, value in variables.items():
        content = content.replace("{{" + key + "}}", value)
    return content


# Matches a leading `---`-delimited YAML block: the vault CLI's frontmatter shape.
_FRONTMATTER_RE = re.compile(r"\A---\n.*?\n---\n?", re.DOTALL)


def _strip_frontmatter(text: str) -> str:
    """Return `text` with a leading frontmatter block removed, body only."""
    return _FRONTMATTER_RE.sub("", text, count=1).lstrip("\n")


# YAML 1.1's double-quoted escapes, the full set PyYAML's emitter and reader know.
_DOUBLE_QUOTED_ESCAPES = {
    "0": "\x00",
    "a": "\x07",
    "b": "\x08",
    "t": "\t",
    "\t": "\t",
    "n": "\n",
    "v": "\x0b",
    "f": "\x0c",
    "r": "\r",
    "e": "\x1b",
    " ": " ",
    '"': '"',
    "/": "/",
    "\\": "\\",
    "N": "\x85",
    "_": "\xa0",
    "L": "\u2028",
    "P": "\u2029",
}
_ESCAPE_RE = re.compile(r"\\(x[0-9A-Fa-f]{2}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)", re.DOTALL)
# Characters a one-line commit body cannot show: every control character, the two
# Unicode line separators, and the byte-order mark.
_UNSHOWABLE_RE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ufeff]")


def _decode_escape(match: re.Match[str]) -> str:
    """Decode one double-quoted escape, leaving an unknown or out-of-range one as written."""
    code = match[1]
    if code[0] in "xuU" and len(code) > 1:
        try:
            return chr(int(code[1:], 16))
        except ValueError:
            return match[0]
    return _DOUBLE_QUOTED_ESCAPES.get(code, match[0])


def _decode_double_quoted(value: str) -> str:
    """Decode the escapes in a double-quoted scalar's text, already folded and unquoted."""
    return _ESCAPE_RE.sub(_decode_escape, value)


def _escaped_break(line: str) -> bool:
    """Report whether a double-quoted line ends in an escaped line break: an odd backslash run."""
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def _fold_lines(parts: list[str], *, double_quoted: bool) -> str:
    """Join a flow scalar's physical lines by YAML's line folding.

    A break between two lines reads as one space, and each empty line between them as
    one newline. In a double-quoted scalar a line ending in an escaped break joins the
    next with nothing, and an escaped space is what carries a space across it.
    """
    joined = ""
    blanks = 0
    escaped = False
    for index, raw in enumerate(parts):
        line = raw if index == 0 else raw.lstrip(" \t")
        if not line and index not in {0, len(parts) - 1}:
            blanks += 1
            continue
        if index:
            joined += "" if escaped else ("\n" * blanks or " ")
        blanks = 0
        escaped = double_quoted and _escaped_break(line)
        joined += line[:-1] if escaped else line.rstrip(" \t")
    return joined


def _fold_scalar(parts: list[str]) -> str:
    """Read a YAML scalar's physical lines as the one-line text a commit body shows.

    Handles the three styles `yaml.safe_dump` emits for a string: plain, single-quoted,
    and double-quoted with every escape. The decoded value then has each control
    character, line separator, and byte-order mark turned into a space and its
    whitespace collapsed, since the summary must stay on one line.
    """
    first = parts[0]
    if first.startswith('"'):
        value = _fold_lines(parts, double_quoted=True)
        value = _decode_double_quoted(value.removeprefix('"').removesuffix('"'))
    else:
        value = _fold_lines(parts, double_quoted=False)
        if first.startswith("'"):
            value = value.removeprefix("'").removesuffix("'").replace("''", "'")
    return " ".join(_UNSHOWABLE_RE.sub(" ", value).split())


def _frontmatter_value(path: Path, key: str) -> str:
    """One string value of a page's frontmatter, folded onto one line and unquoted, or ''.

    The CLI wraps a long value onto indented continuation lines, so every line after
    `key:` up to the next column-0 key belongs to it.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    block = _FRONTMATTER_RE.match(text)
    if not block:
        return ""
    # Only a newline ends a line here: a quoted scalar may hold a raw U+2028 or U+0085,
    # which `str.splitlines` would also split on.
    lines = block.group(0).split("\n")[1:]
    for index, line in enumerate(lines):
        if not line.startswith(f"{key}:"):
            continue
        parts = [line.removeprefix(f"{key}:").strip()]
        for continuation in lines[index + 1 :]:
            if continuation and not continuation[:1].isspace():
                break
            parts.append(continuation.strip(" \t"))
        while len(parts) > 1 and not parts[-1]:
            parts.pop()
        return _fold_scalar(parts) if parts[0] else ""
    return ""


def _learning_line(path: Path) -> str:
    """One learning as the sweep's list shows it, by path alone when it has no readable title."""
    values = (_frontmatter_value(path, "title"), _frontmatter_value(path, "summary"))
    about = " | ".join(filter(None, values))
    return f"- learnings/{path.name}: {about}" if about else f"- learnings/{path.name}"


def _backlog_lines(text: str) -> list[str]:
    """Each kind heading and item title line of a backlog, marking the items that have detail."""
    lines = [line for line in text.splitlines() if line.strip()]
    listed: list[str] = []
    for index, line in enumerate(lines, start=1):
        if line.startswith("## "):
            listed.append(f"#{line}")
        elif line.startswith("- "):
            has_detail = index < len(lines) and lines[index][:1].isspace()
            listed.append(f"{line} (has detail)" if has_detail else line)
    return listed


class Sweep:
    """The memory sweep pipeline: gate -> detach -> run -> validate."""

    def __init__(
        self,
        store: Store,
        config: SessionMemoryConfig,
        runner: Runner | None = None,
        vault: VaultCLI | None = None,
        *,
        env: Mapping[str, str] | None = None,
        vault_root: Path | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.store = store
        self.config = config
        self.runner = runner
        self.vault = vault
        # Choosing a CLI runs a version handshake, which the worker pays after it
        # detaches rather than the hook paying it inside Claude Code's budget.
        self.vault_root = vault_root
        # The env run_sweep resolved the vault/store from, not a fresh read of
        # os.environ: a vault found via `[vault] root` in the config is invisible
        # to the environment a second, independent read would see.
        self.env = env if env is not None else os.environ
        self.sleep = sleep
        self.failed_sweeps = FailedSweeps(store.state_dir)

    def trigger(self, event: dict[str, Any]) -> bool:
        """Gate the sweep and, if worthwhile, spawn the detached worker. Never raises.

        A session too short to sweep still starts a worker when an earlier session's failed
        sweep waits for a retry.

        Returns:
            bool: True only when a worker was spawned, so a caller can tell whether that
                worker will follow up on the vault after the hook returns.
        """
        with contextlib.suppress(Exception):
            job = self._gate(event)
            if job is not None or (self._refusal(event) is None and self.failed_sweeps.retryable()):
                return self._spawn_detached(job)
        return False

    def _shortfall(self, window: list[dict[str, Any]]) -> str | None:
        """Why a session is not worth any memory, or None when it clears every floor.

        Governs the whole sweep, not just the log: a session that falls short writes
        no learning, no backlog item, and no log, and never spawns the model pass.
        Two floors on the human's own messages, because a single instruction
        answered at length clears a combined message count. Every measure is
        reported against its floor so a skip explains itself.
        """
        meaningful = transcript.meaningful_messages(window)
        substance = transcript.user_substance(meaningful)
        counts = (
            f"exchanges {len(meaningful)}/{self.config.min_exchanges}, "
            f"user messages {substance.messages}/{self.config.min_user_messages}, "
            f"user chars {substance.characters}/{self.config.min_user_chars}"
        )
        short = (
            len(meaningful) < self.config.min_exchanges
            or substance.messages < self.config.min_user_messages
            or substance.characters < self.config.min_user_chars
        )
        return f"below threshold ({counts})" if short else None

    def _refusal(self, event: dict[str, Any]) -> str | None:
        """Why this event may never start a sweep, or None, without reading the transcript."""
        if sweeps_off(self.env):
            return f"disabled by {SWEEP_ENABLED_ENV}"
        # The event carries the main conversation's transcript, not the subagent's.
        if event.get("agent_id"):
            return "subagent"
        return None

    def _job_from_entries(
        self, entries: list[dict[str, Any]], *, transcript_path: str, cwd: str, session_id: str
    ) -> SweepJob | str:
        """Build the sweep over what no manual sweep covered, or say which floor it misses."""
        window = transcript.window_since_manual_sweep(entries)
        shortfall = self._shortfall(window)
        if shortfall is not None:
            return shortfall
        return SweepJob(
            window=window,
            cwd=cwd,
            session_id=session_id,
            # Read from every entry rather than the window: the bridge entry is
            # written at the top of the transcript, before any manual sweep.
            session_url=transcript.session_url(entries),
            started=transcript.session_start(entries),
            transcript_path=transcript_path,
            opening_folder=transcript.opening_folder(entries),
        )

    def _gate(self, event: dict[str, Any]) -> SweepJob | None:
        """Return a SweepJob, or None when the session is not worth sweeping.

        Takes no lock: a sweep already running for this project only delays this
        one, and the detached worker waits for it in `_await_lock`. Never raises.
        Every None is logged with its reason, since a gate that declines silently
        is indistinguishable from a hook that never ran.
        """
        try:
            refusal = self._refusal(event)
            if refusal is not None:
                _log.info("sweep skipped: %s", refusal)
                return None
            transcript_path = event.get("transcript_path") or self.store.read_transcript_pointer()
            if not transcript_path:
                _log.info("sweep skipped: no transcript")
                return None
            entries = transcript.read_entries(transcript_path)
            if transcript.is_headless_session(entries):
                _log.info("sweep skipped: headless session")
                return None
            job = self._job_from_entries(
                entries,
                transcript_path=str(transcript_path),
                cwd=str(event.get("cwd") or Path.cwd()),
                session_id=str(event.get("session_id") or "") or Path(transcript_path).stem,
            )
            if isinstance(job, str):
                _log.info("sweep skipped: %s", job)
                return None
        except Exception:  # noqa: BLE001 - gate must never raise
            _log.exception("sweep gate failed")
            return None
        job.base_commit = self.store.read_base_commit()
        return job

    def _await_lock(self, lock: Lock) -> bool:
        """Wait for the project's lock, returning False once `queue_wait` has passed.

        A lock that fails for any reason but contention ends the wait at once, since
        polling cannot fix a lock file that cannot be opened.

        Counts polls rather than reading a clock, so the wait is the sum of the
        sleeps asked for and a test can drive it without real time passing.
        """
        if lock.acquire():
            return True
        if lock.error:
            _log.warning("sweep skipped: lock unavailable: %s", lock.error)
            return False
        _log.info("sweep queued: another sweep holds the lock")
        polls = 0
        limit = queue_wait(self.config)
        while polls * QUEUE_POLL < limit:
            self.sleep(QUEUE_POLL)
            polls += 1
            if lock.acquire():
                _log.info("sweep dequeued after about %.0fs", polls * QUEUE_POLL)
                return True
            if lock.error:
                _log.warning("sweep skipped: lock unavailable: %s", lock.error)
                return False
        _log.warning("sweep skipped: lock still held after %.0fs", polls * QUEUE_POLL)
        return False

    def _prepare(self, job: SweepJob, *, title: str = "") -> tuple[Target, str] | str:
        """Resolve where to write and compose this session's log command, or the skip reason.

        The command is built here rather than run here: a session whose work git
        already records must leave no log behind, and a file scaffolded before the
        model runs cannot be un-created without deleting a note. Every argument
        is resolved so the model only runs the command, never composes one, and
        the CLI still owns the filename and the frontmatter.
        """
        if self.vault is None:
            return "no CLI: neither PATH nor the plugin shim"
        env = dict(self.env)
        # The record speaks only for a folder that is gone. The list decides for any other,
        # so an entry the person deletes stops counting at once.
        if (
            job.opening_folder
            and not Path(job.opening_folder).is_dir()
            and excluded_sessions.is_recorded(job.session_id, env=env)
        ):
            return EXCLUDED_REASON
        # The conversation belongs to the folder it was opened in, so a session that left an
        # excluded folder stays excluded. An unanswered check stops the sweep too, since the
        # folder can be an excluded one.
        if job.opening_folder and job.opening_folder != job.cwd:
            opened = self.vault.project_lookup(
                cwd=Path(job.opening_folder), env=env, timeout=WORKER_CLI_TIMEOUT
            )
            if opened.paths is None and opened.reason != UNREGISTERED_REASON:
                return opened.reason
        lookup = self.vault.project_lookup(cwd=Path(job.cwd), env=env, timeout=WORKER_CLI_TIMEOUT)
        if lookup.paths is None:
            return lookup.reason
        target = Target.from_paths(lookup.paths)
        if target is None:
            missing = next(k for k in Target.REQUIRED if not lookup.paths.get(k))
            return f"project payload lacked {missing}"
        return target, self._log_command(job, title=title)

    def compose(
        self, job: SweepJob, *, manual: bool = False, earlier_messages: Path | None = None
    ) -> tuple[Target, str] | str:
        """Resolve where this sweep writes and render its prompt, or say why it cannot run.

        `manual` renders for a sweep run in the user's own session: the template's
        manual passages, no transcript, since that agent saw the conversation, and the
        log's title on the command line, since no environment carries it there.
        `earlier_messages` is the file holding what that agent lost to a compaction.
        """
        prepared = self._prepare(job, title=_log_moment(job.started) if manual else "")
        if isinstance(prepared, str):
            return prepared
        target, log_command = prepared
        # A project registered on another machine has no folder until its first
        # page is written, and the model runs inside the folder.
        target.project_dir.mkdir(parents=True, exist_ok=True)
        existing_memory = self._existing_memory(target)
        reserved_chars = max(0, len(existing_memory) - MEMORY_LIST_ALLOWANCE)
        prompt = _render_template(
            PROMPT_PATH,
            manual=manual,
            transcript=""
            if manual
            else _transcript_text(job.window, reserved_chars=reserved_chars),
            existing_memory=existing_memory,
            git_context=_git_context(job.cwd),
            capture_criteria=CRITERIA_PATH.read_text(encoding="utf-8"),
            vault_cli=self.vault.command if self.vault else "",
            repo=job.cwd,
            project_dir=str(target.project_dir),
            earlier_messages=_render_template(
                EARLIER_MESSAGES_PROMPT_PATH, earlier_messages_path=str(earlier_messages)
            )
            if earlier_messages
            else "",
            log_command=log_command,
            nothing_sentinel=NOTHING_TO_RECORD,
            changes=self._changes(job),
            existing_log=self._existing_log(target, job.session_id),
        )
        return target, prompt

    def _log_command(self, job: SweepJob, *, title: str = "") -> str:
        """Build the `sessionmemory write-log` command line, complete except for the body.

        The body is the one thing the model composes rather than runs, because the
        summary does not exist until it writes one, and it arrives on stdin through
        `--body-file -` so its quoting cannot be mangled. Everything that decides
        placement, filename, and frontmatter stays resolved here. The worker leaves the
        title off the line and hands it over in the environment, because a model asked
        to type it rewrites it; a manual sweep has no such channel, so `title` puts it
        on the line.
        """
        args = [
            self.vault.command if self.vault else "",
            "write-log",
            "--session-id",
            job.session_id,
            "--cwd",
            job.cwd,
        ]
        if job.session_url:
            args += ["--url", job.session_url]
        if title:
            args += ["--title", title]
        return shlex.join(args)

    def _changes(self, job: SweepJob) -> str:
        """Commit subjects since the session started, or '' when there is no base."""
        if job.changes is not None:
            return job.changes
        if not job.base_commit:
            return ""
        try:
            proc = subprocess.run(  # noqa: S603
                ["git", "log", "--format=%h %s", f"{job.base_commit}..HEAD"],  # noqa: S607
                cwd=job.cwd,
                capture_output=True,
                text=True,
                timeout=_GIT_TIMEOUT,
                check=False,
                env=git_safe_env(os.environ),
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return proc.stdout.strip() if proc.returncode == 0 else ""

    def _find_log(self, target: Target, session_id: str) -> tuple[Path, str] | None:
        """This session's log path and full text, or None when it has none yet.

        The matching `session_id:` line is matched literally rather than parsed as
        YAML: the hooks carry no dependencies, and the CLI is the only writer of
        this field.
        """
        if not session_id:
            return None
        try:
            candidates = sorted(target.logs_dir.glob("*.md"))
        except OSError:
            return None
        needle = f"session_id: {session_id}"
        for path in candidates:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if needle in text:
                return path, text
        return None

    def _existing_log(self, target: Target, session_id: str) -> str:
        """This session's log body, with no frontmatter, or '' when it has none yet.

        `sessionmemory write-log` replaces the body on every call, so a second sweep of one
        session has to resend everything the first sweep wrote. The frontmatter block
        is stripped before returning, since this text is interpolated straight into a
        template the model is told to carry forward into the new body, and frontmatter
        carried into a note's body corrupts it on the next `sessionmemory write-log`.
        """
        found = self._find_log(target, session_id)
        return _strip_frontmatter(found[1]) if found else ""

    def _run_worker(self, job: SweepJob | None) -> None:
        """Sweep the session that ended, then retry failed sweeps while they succeed.

        Stops at the first failure, since a blocked API key fails every one of them.
        """
        if job is not None:
            self._run_job(job)
            if self.failed_sweeps.load(job.session_id) is not None:
                return
        for failure in self.failed_sweeps.retryable()[:RETRIES_PER_WORKER]:
            if not self._retry(failure.session_id):
                break
        # The hook leaves the vault's sync to any worker it spawned, and a retry that
        # never reached the model has not done one.
        if job is None and (clause := self._sync_clause(None)):
            _log.info("sweep retries ended%s", clause)

    def _retry(self, session_id: str) -> bool:
        """Sweep an earlier session again; True when it no longer waits for a sweep.

        Never waits for the lock: a worker that holds it retries failures itself.
        """
        log.bind(step="sweep", session=session_id)
        lock = Lock(self.store.lock_path)
        if not lock.acquire():
            _log.info("sweep retry skipped: another sweep holds the lock")
            return False
        try:
            # Read under the lock: another worker can have swept it since it was listed.
            failure = self.failed_sweeps.load(session_id)
            if failure is None:
                return True
            entries = transcript.read_entries(failure.transcript_path)
            job = self._job_from_entries(
                entries,
                transcript_path=failure.transcript_path,
                cwd=failure.cwd,
                session_id=session_id,
            )
            if isinstance(job, str):
                _log.info("sweep retry dropped: %s", job)
                self.failed_sweeps.clear(session_id)
                return True
            job.changes = failure.changes
            _log.info("sweep retried: failed before with %s", failure.reason)
            self._sweep_under_lock(job, lock)
            remaining = self.failed_sweeps.load(session_id)
            if remaining == failure:
                # The run stopped before the model. Unless it counts as an attempt, this
                # session stays first in line and holds up every other one.
                self.failed_sweeps.record(replace(failure, last_attempt=time.time()))
            return remaining is None
        finally:
            lock.release()

    def _settle(self, job: SweepJob, result: RunResult) -> None:
        """Remember a failed run so a later worker can retry it, or forget an earlier failure."""
        if result.success:
            self.failed_sweeps.clear(job.session_id)
            return
        now = time.time()
        cause, tail = _failure_text(result)
        self.failed_sweeps.record(
            FailedSweep(
                session_id=job.session_id,
                transcript_path=job.transcript_path,
                cwd=job.cwd,
                reason=cause or tail or f"claude exited {result.exit_code}",
                changes=self._changes(job),
                failed_at=now,
                last_attempt=now,
                retry=not result.billed,
            )
        )

    def _run_job(self, job: SweepJob) -> list[str]:
        """Take the lock and sweep one session.

        Waits behind any sweep already running for this project, and returns no
        notes when that wait runs out. Releases the lock it took and never raises
        (it runs in a detached worker with no one to catch it). Returns the
        remediation notes.
        """
        lock = Lock(self.store.lock_path)
        log.bind(step="sweep", session=job.session_id)
        if not self._await_lock(lock):
            # SessionEnd left this session's sync to the worker. A sweep still holding the
            # lock syncs when it ends; this one skips while it runs, so it never pushes that
            # sweep's unchecked writes.
            if clause := self._sync_clause(None):
                _log.info("sweep not run%s", clause)
            return []
        try:
            return self._sweep_under_lock(job, lock)
        finally:
            lock.release()

    def _sweep_under_lock(self, job: SweepJob, lock: Lock) -> list[str]:
        """Build the prompt, run the agent, validate its writes, commit, and log.

        The caller holds `lock` and releases it. Never raises. Returns the remediation notes.
        """
        if self.runner is None:
            _log.info("sweep skipped: no runner")
            return []
        synced = False
        try:
            job.cwd = existing_folder(job.cwd, self.store.root)
            if self.vault is None and self.vault_root is not None:
                self.vault = VaultCLI.for_root(
                    self.vault_root, env=self.env, version_timeout=WORKER_CLI_TIMEOUT
                )
            composed = self.compose(job)
            if isinstance(composed, str):
                _log.info("sweep skipped: %s", composed)
                return []
            target, prompt = composed
            started_at = time.time()
            guard = WriteGuard(
                state_dir=self.store.state_dir,
                vault_root=self.vault.root if self.vault else None,
            )
            guard.capture_local(target)
            before = snapshot.take(target.project_dir)
            result = self.runner.run(
                prompt,
                cwd=str(target.project_dir),
                extra_env={LOG_TITLE_ENV: _log_moment(job.started)},
            )
            self._settle(job, result)
            changes = snapshot.diff(before, snapshot.take(target.project_dir))
            _log.debug("claude ran %.1fs", time.time() - started_at)
            notes = guard.validate_writes(result.changed_files, target, changes)
            notes.extend(guard.enforce_shapes(changes, target))
            # The sentinel also appears in the transcript the agent summarizes, so
            # an actual write outranks it: a run that wrote something did record.
            if NOTHING_TO_RECORD in result.text and not changes.touched() and not changes.deleted:
                notes.append("nothing to record")
            found = self._find_log(target, job.session_id)
            note = _frontmatter_value(found[0], "summary") if found else ""
            commit_clause = self._commit(note, own_lock=lock.path)
            commit_clause += self._sync_clause(lock.path)
            synced = True
            self._log_result(result, changes=changes, commit=commit_clause, notes=notes)
        except Exception:  # noqa: BLE001 - the detached worker must never raise
            _log.exception("sweep worker failed")
            return []
        else:
            return [*notes, commit_clause]
        finally:
            # SessionEnd starts no sync of its own once a worker spawned, so a worker that
            # stops early still owes the session's commit one.
            if not synced and (clause := self._sync_clause(lock.path)):
                _log.info("sweep ended early%s", clause)

    def _sync_clause(self, own_lock: Path | None) -> str:
        """Push the vault when sync is on; the outcome as a log clause with its separator.

        Skips the network when nothing waits to push: the next session start pulls.
        `own_lock` is the sweep lock this worker holds, or None when it holds none.
        """
        root = self.vault.root if self.vault is not None else self.vault_root
        if not self.config.vault_sync or root is None:
            return ""
        synced = sync_vault(root, env=self.env, own_sweep_lock=own_lock, only_when_ahead=True)
        return f", {synced.describe()}"

    def _commit(self, note: str, *, own_lock: Path) -> str:
        """Commit the vault unless another sweep is still writing; the outcome for the log.

        Skipping loses nothing: when two workers finish at once both may skip, and the
        next hook commits what they left.
        """
        if self.vault is None:
            return "commit skipped: no vault"
        if any_in_progress(self.env, except_path=own_lock):
            return "commit skipped: another sweep in progress"
        return self.vault.commit(env=self.env, note=note).describe()

    def _log_result(
        self, result: RunResult, *, changes: Changes, commit: str, notes: list[str]
    ) -> None:
        """One line for the run: what it wrote and how the commit went, or why it failed."""
        # Validation, shape checks, and the commit run whether or not claude succeeded.
        outcome = f"{changes.describe()}, {commit}"
        suffix = f" (notes: {'; '.join(notes)})" if notes else ""
        if result.success:
            _log.info("sweep finished: ok, %s%s", outcome, suffix)
            return
        cause, tail = _failure_text(result)
        parts = [part for part in (cause, f"stderr: {tail}" if tail else "") if part]
        _log.error(
            "sweep failed: claude exited %s (%s), %s%s",
            result.exit_code,
            "; ".join(parts) or "no output",
            outcome,
            suffix,
        )

    def _existing_memory(self, target: Target) -> str:
        """List every learning and backlog item, so the agent can match a candidate to any of them.

        A list rather than the text, since a project's full text outgrows any size worth
        sending and a cut would hide pages. The agent opens the few that look related.
        """
        sections: list[str] = []
        if target.learnings_dir.is_dir():
            pages = sorted(
                path for path in target.learnings_dir.glob("*.md") if not is_debris(path.name)
            )
            heading = f"## learnings/ ({len(pages)} pages)"
            sections.append("\n".join([heading, *map(_learning_line, pages)]))
        with contextlib.suppress(OSError):
            backlog = target.backlog_path.read_text(encoding="utf-8", errors="replace")
            sections.append("\n".join(["## backlog.md", *_backlog_lines(backlog)]))
        return "\n\n".join(sections)

    def _spawn_detached(self, job: SweepJob | None) -> bool:
        """Run the worker in a daemon that outlives session teardown; True once it started."""
        return daemon.detach(
            lambda: self._run_worker(job), out_path=self.store.state_dir / "sweep.out", name="sweep"
        )


def run_sweep(
    event: dict[str, Any],
    *,
    env: Mapping[str, str],
    store: Store | None = None,
    config: SessionMemoryConfig | None = None,
) -> bool:
    """Build the store/config/runner from the event and trigger the sweep. Never raises.

    Returns True only when a sweep worker was spawned.

    Holds the construction so that `sessionend.py` stays a thin script.

    `store` lets a caller that already resolved one for its own log line pass it
    straight through: `Store.for_cwd` runs a git call, and a hook that already paid
    for it once inside a tight timeout budget should not pay for it again. `config`
    does the same for a caller that already loaded one through `hookmain.begin`.
    """
    cwd = Path(event.get("cwd") or Path.cwd())
    if store is None:
        store = Store.for_cwd(cwd=cwd, env=env)
    if config is None:
        config = SessionMemoryConfig.load(project_dir=env.get("CLAUDE_PROJECT_DIR"))
    root = VaultCLI.locate(env=env, configured=config.vault_root)
    if root is None:
        _log.info("sweep skipped: no vault")
        return False
    # The sweep agent runs the vault CLI itself, and the CLI reads its root only
    # from the environment. Pin the root this process resolved, or a vault found
    # via `[vault] root` in the config is invisible to every command the agent runs.
    runner = ClaudeRunner(
        model=config.sweep_model,
        save_transcript=config.sweep_save_transcript,
        timeout=config.sweep_timeout,
        extra_env={ROOT_ENV: str(root)},
    )
    return Sweep(store, config, runner, env=env, vault_root=root).trigger(event)
