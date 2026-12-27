"""Verify the sweep: lock, queue, gate threshold, write validation, and run_job."""

from __future__ import annotations

import errno
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sessionhooks import excluded_sessions  # ty: ignore[unresolved-import]
from sessionhooks import guard as guard_mod  # ty: ignore[unresolved-import]
from sessionhooks import locks as locks_mod  # ty: ignore[unresolved-import]
from sessionhooks import sweep as sweep_mod  # ty: ignore[unresolved-import]
from sessionhooks.commit import CommitOutcome, commit_vault  # ty: ignore[unresolved-import]
from sessionhooks.config import SessionMemoryConfig  # ty: ignore[unresolved-import]
from sessionhooks.guard import WriteGuard  # ty: ignore[unresolved-import]
from sessionhooks.locks import Lock, any_in_progress, in_progress  # ty: ignore[unresolved-import]
from sessionhooks.runner import LOG_TITLE_ENV, RunResult  # ty: ignore[unresolved-import]
from sessionhooks.snapshot import Changes  # ty: ignore[unresolved-import]
from sessionhooks.store import LOCK_NAME, Store, state_root  # ty: ignore[unresolved-import]
from sessionhooks.sweep import Sweep, SweepJob, Target  # ty: ignore[unresolved-import]
from sessionhooks.vaultcli import (  # ty: ignore[unresolved-import]
    EXCLUDED_REASON,
    WORKER_CLI_TIMEOUT,
    Lookup,
)

from sessionmemory.lib.frontmatter import serialize
from tests._env import clean_environ
from tests.plugin._git_factory import git, init_repo, remote_with_clones
from tests.plugin._store_factory import store_at
from tests.plugin._transcript_factory import compaction as _compaction
from tests.plugin._transcript_factory import user as _user
from tests.plugin._transcript_factory import write_transcript as _write_transcript
from tests.plugin.conftest import capture_hooks_log, hooks_log_text

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from pytest_mock import MockerFixture


class _FakeRunner:
    """Duck-typed Runner that reports a canned set of changed files; never spawns claude."""

    def __init__(self, changed_files: list[str]) -> None:
        self.changed_files = changed_files

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        return RunResult(
            success=True,
            exit_code=0,
            changed_files=list(self.changed_files),
            text="done",
            stderr="",
        )


class _WritingRunner:
    """Runner that performs filesystem actions during the run without reporting them."""

    def __init__(self, action: Callable[[], object], *, text: str = "done") -> None:
        self.action = action
        self.text = text

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        self.action()
        return RunResult(success=True, exit_code=0, changed_files=[], text=self.text, stderr="")


# ---------------------------------------------------------------------------
# Target
# ---------------------------------------------------------------------------


def test_target_is_built_from_the_flattened_resolve_payload():
    """Verify Target reads the flattened resolve payload and carries its one write root."""
    target = Target.from_paths(
        {
            "project_dir": "/v/projects/demo",
            "learnings": "/v/projects/demo/learnings",
            "backlog": "/v/projects/demo/backlog.md",
            "logs": "/v/projects/demo/logs",
        }
    )

    assert target.project_dir == Path("/v/projects/demo")
    assert target.backlog_path == Path("/v/projects/demo/backlog.md")
    assert target.roots == (Path("/v/projects/demo"),)


def test_target_needs_every_key():
    """Verify Target.from_paths yields None when the payload is missing a required key."""
    assert Target.from_paths({"project_dir": "/v/projects/demo"}) is None


# ---------------------------------------------------------------------------
# Lock
# ---------------------------------------------------------------------------


def test_lock_acquire_succeeds_when_free(tmp_path: Path) -> None:
    """Verify acquire returns True and creates the lock file when nobody holds it."""
    # Given a lock path under a not-yet-created dir
    lock = Lock(tmp_path / "state" / "sweep.lock")
    # When acquiring / Then it succeeds and the file exists
    assert lock.acquire() is True
    assert lock.path.exists()
    lock.release()


def test_lock_second_holder_is_refused(tmp_path: Path) -> None:
    """Verify a second Lock on the same path is refused while the first holds it."""
    # Given a held lock
    first = Lock(tmp_path / "state" / "sweep.lock")
    assert first.acquire() is True
    # When a second holder tries / Then it is refused
    try:
        assert Lock(tmp_path / "state" / "sweep.lock").acquire() is False
    finally:
        first.release()


def test_lock_is_free_again_after_release(tmp_path: Path) -> None:
    """Verify releasing frees the lock for a new holder and a second release never raises."""
    # Given a lock acquired then released twice
    lock = Lock(tmp_path / "state" / "sweep.lock")
    assert lock.acquire() is True
    lock.release()
    lock.release()
    # When a new holder tries / Then it succeeds
    again = Lock(tmp_path / "state" / "sweep.lock")
    assert again.acquire() is True
    again.release()


def test_lock_release_by_a_non_holder_leaves_the_holder_alone(tmp_path: Path) -> None:
    """Verify releasing a Lock that never acquired does not free another holder's lock."""
    # Given a held lock
    path = tmp_path / "state" / "sweep.lock"
    holder = Lock(path)
    assert holder.acquire() is True
    try:
        # When a never-acquired Lock on the same path releases
        Lock(path).release()
        # Then the holder still holds it
        assert Lock(path).acquire() is False
    finally:
        holder.release()


def test_lock_left_on_disk_by_a_dead_holder_is_free(tmp_path: Path) -> None:
    """Verify a lock file nobody holds a lock on is free, whatever it contains."""
    # Given a lock file left behind with old content
    path = tmp_path / "state" / "sweep.lock"
    path.parent.mkdir(parents=True)
    path.write_text("12345.0", encoding="utf-8")
    lock = Lock(path)
    # When acquiring / Then it succeeds
    assert lock.acquire() is True
    lock.release()


def test_lock_is_released_when_its_holder_process_exits(tmp_path: Path) -> None:
    """Verify the kernel frees the lock when a holder exits without releasing it."""
    # Given a process that takes the lock and exits without unlocking
    path = tmp_path / "state" / "sweep.lock"
    path.parent.mkdir(parents=True)
    code = (
        "import fcntl, os, sys\n"
        "fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)\n"
        "fcntl.flock(fd, fcntl.LOCK_EX)\n"
    )
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)
    lock = Lock(path)
    # When acquiring / Then it succeeds
    assert lock.acquire() is True
    lock.release()


def test_lock_acquire_fails_when_the_parent_directory_cannot_be_created(tmp_path: Path) -> None:
    """Verify acquire fails open when the lock's parent directory cannot be made."""
    # Given a plain file occupying the path the lock's parent directory needs
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    lock = Lock(blocker / "sweep.lock")
    # When acquiring / Then it fails rather than raising
    assert lock.acquire() is False


def test_lock_reports_no_error_when_another_holder_has_it(tmp_path: Path) -> None:
    """Verify contention is told apart from a failure: it leaves no error behind."""
    first = Lock(tmp_path / "state" / "sweep.lock")
    assert first.acquire() is True
    second = Lock(first.path)
    try:
        assert second.acquire() is False
        assert second.error == ""
    finally:
        first.release()


def test_lock_names_the_error_when_its_directory_cannot_be_made(tmp_path: Path) -> None:
    """Verify a lock that cannot be created records why, so a caller stops waiting on it."""
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    lock = Lock(blocker / "sweep.lock")
    assert lock.acquire() is False
    assert lock.error


def test_lock_names_a_flock_failure_that_is_not_contention(tmp_path: Path, mocker) -> None:
    """Verify only EWOULDBLOCK means held; any other flock error is recorded as a failure."""
    mocker.patch.object(
        locks_mod.fcntl,
        "flock",
        autospec=True,
        side_effect=OSError(errno.ENOLCK, "No locks available"),
    )
    lock = Lock(tmp_path / "state" / "sweep.lock")
    assert lock.acquire() is False
    assert "No locks available" in lock.error


def _deny_open(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    """Make `os.open` refuse `path` the way a lock file with no permissions would."""
    real = os.open

    def _open(target: str | Path, flags: int, mode: int = 0o777) -> int:
        if Path(target) == path:
            raise PermissionError(errno.EACCES, "Permission denied", str(target))
        return real(target, flags, mode)

    monkeypatch.setattr(sweep_mod.os, "open", _open)


def test_in_progress_false_when_the_lock_cannot_be_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify an unopenable lock file reads as no sweep, so a commit is not skipped forever."""
    # Given a lock file nobody can open, in a project and under the state root
    store = store_at(tmp_path)
    store.state_dir.mkdir(parents=True)
    store.lock_path.touch()
    env = {"XDG_STATE_HOME": str(tmp_path / "xdg")}
    other = _project_lock(env, "other")
    other.parent.mkdir(parents=True)
    other.touch()
    _deny_open(monkeypatch, store.lock_path)
    _deny_open(monkeypatch, other)
    # When checking / Then no sweep is reported
    assert in_progress(store) is False
    assert any_in_progress(env) is False


def test_run_job_gives_up_at_once_when_the_lock_is_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a lock that fails for a reason other than contention ends the wait immediately."""
    # Given a lock file that cannot be opened
    hooks_log = capture_hooks_log(tmp_path)
    store = _job_store(tmp_path)
    store.lock_path.touch()
    _deny_open(monkeypatch, store.lock_path)
    waits: list[float] = []
    runner = _RecordingRunner()
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        runner,
        _FakeVault(_target_at(tmp_path / "vault")),
        sleep=waits.append,
    )
    # When the worker runs
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))
    # Then it never waited or ran, and logged why
    assert notes == []
    assert waits == []
    assert runner.prompt is None
    assert re.search(
        r"WARNING.*sweep skipped: lock unavailable: .*Permission denied", hooks_log_text(hooks_log)
    )


def test_run_job_stops_waiting_when_the_lock_becomes_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a queued worker stops polling once the lock fails for a reason other than contention."""
    # Given a lock another worker holds, whose file stops opening while this one waits
    hooks_log = capture_hooks_log(tmp_path)
    store = _job_store(tmp_path)
    held = Lock(store.lock_path)
    assert held.acquire() is True
    waits: list[float] = []

    def _sleep(seconds: float) -> None:
        waits.append(seconds)
        _deny_open(monkeypatch, store.lock_path)

    runner = _RecordingRunner()
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        runner,
        _FakeVault(_target_at(tmp_path / "vault")),
        sleep=_sleep,
    )
    try:
        # When the worker runs
        notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))
    finally:
        held.release()
    # Then it gave up after one poll without running
    assert notes == []
    assert waits == [sweep_mod.QUEUE_POLL]
    assert runner.prompt is None
    assert "sweep skipped: lock unavailable: " in hooks_log_text(hooks_log)


# ---------------------------------------------------------------------------
# in_progress
# ---------------------------------------------------------------------------


def test_in_progress_true_while_a_worker_holds_the_lock(tmp_path: Path) -> None:
    """Verify a held lock reads as a worker in progress."""
    # Given a store whose lock a worker holds
    store = store_at(tmp_path)
    worker = Lock(store.lock_path)
    assert worker.acquire() is True
    try:
        # When checking / Then a worker is reported
        assert in_progress(store) is True
    finally:
        worker.release()


def test_in_progress_false_after_the_worker_releases(tmp_path: Path) -> None:
    """Verify a released lock reads as no worker, and the probe leaves it free."""
    # Given a store whose worker released its lock
    store = store_at(tmp_path)
    worker = Lock(store.lock_path)
    assert worker.acquire() is True
    worker.release()
    # When checking / Then no worker is reported
    assert in_progress(store) is False
    # And the probe released what it took
    after = Lock(store.lock_path)
    assert after.acquire() is True
    after.release()


def test_in_progress_false_when_no_lock_exists(tmp_path: Path) -> None:
    """Verify a store with no lock file reads as no worker holding it."""
    # Given a store with no lock file at all
    store = store_at(tmp_path)
    # When checking / Then no worker is reported
    assert in_progress(store) is False
    assert not store.lock_path.exists()


# ---------------------------------------------------------------------------
# any_in_progress
# ---------------------------------------------------------------------------


def _project_lock(env: dict[str, str], name: str) -> Path:
    """The sweep lock path of a project's store under the state root `env` names."""
    return state_root(env) / name / LOCK_NAME


def test_any_in_progress_sees_another_projects_lock(tmp_path: Path) -> None:
    """Verify a lock held by any project under the state root reads as a sweep running."""
    # Given two project stores under one state root, one of them locked
    env = {"XDG_STATE_HOME": str(tmp_path / "xdg")}
    held = Lock(_project_lock(env, "aaaa"))
    assert held.acquire() is True
    idle = _project_lock(env, "bbbb")
    idle.parent.mkdir(parents=True)
    idle.touch()
    try:
        # When checking / Then a sweep is reported
        assert any_in_progress(env) is True
    finally:
        held.release()
    # And none once it is released
    assert any_in_progress(env) is False


def test_any_in_progress_false_with_no_state_root(tmp_path: Path) -> None:
    """Verify a machine with no state root yet reads as no sweep running."""
    assert any_in_progress({"XDG_STATE_HOME": str(tmp_path / "missing")}) is False


def test_any_in_progress_skips_the_excepted_lock(tmp_path: Path) -> None:
    """Verify a worker asking about other sweeps does not count its own lock."""
    # Given a worker holding its own project's lock
    env = {"XDG_STATE_HOME": str(tmp_path / "xdg")}
    own = Lock(_project_lock(env, "aaaa"))
    assert own.acquire() is True
    try:
        # When checking with its own lock excepted / Then no other sweep is reported
        assert any_in_progress(env, except_path=own.path) is False
        assert any_in_progress(env) is True
    finally:
        own.release()


# ---------------------------------------------------------------------------
# Sweep._gate
# ---------------------------------------------------------------------------


def _assistant(text: str) -> dict:
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def _meaningful(n: int) -> list[dict]:
    # User turns are verbose enough to clear the substance floors, so these cases
    # exercise the message-count threshold in isolation.
    return [
        _user(f"u{i} " + "detail " * 40) if i % 2 == 0 else _assistant(f"a{i}") for i in range(n)
    ]


def test_gate_below_threshold_returns_none(tmp_path: Path) -> None:
    """Verify gate returns None below min_exchanges."""
    # Given a sparse transcript (2 meaningful) and a threshold of 5
    store = store_at(tmp_path)
    t_file = tmp_path / "sparse.jsonl"
    _write_transcript(t_file, [_user("hi"), _assistant("yo")])
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    event = {"cwd": str(tmp_path), "transcript_path": str(t_file)}
    # When gating
    result = sweep._gate(event)
    # Then None is returned
    assert result is None


def _manual_sweep_turn() -> list[dict]:
    """A finished `/sessionmemory:sweep` turn: the command, its check run, the result."""
    check = "/plugin/hooks/sweep-check.py"
    return [
        _user("<command-name>/sessionmemory:sweep</command-name>"),
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "tool_use", "id": "tu_c", "name": "Bash", "input": {"command": check}}
                ]
            },
        },
        {
            "type": "user",
            "message": {"content": [{"type": "tool_result", "tool_use_id": "tu_c", "content": ""}]},
        },
    ]


@pytest.mark.parametrize("compacted", [False, True])
def test_gate_skips_a_session_already_swept_by_hand(tmp_path: Path, compacted: bool) -> None:
    """Verify a finished manual sweep leaves only the short tail after it to judge."""
    # Given a long session, a finished manual sweep, then one more exchange
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    t_file = tmp_path / "swept.jsonl"
    entries = [
        *_meaningful(20),
        *(_compaction() if compacted else []),
        *_manual_sweep_turn(),
        _user("thanks"),
        _assistant("bye"),
    ]
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]))

    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then the sweep is skipped as below threshold
    assert result is None
    assert "sweep skipped: below threshold (exchanges 2/" in hooks_log_text(hooks_log)


def test_gate_counts_the_work_before_a_compaction(tmp_path: Path) -> None:
    """Verify a session that compacted near its end is still swept, over all of it."""
    # Given a long session that compacted just before one last exchange
    t_file = tmp_path / "compacted.jsonl"
    _write_transcript(
        t_file, [*_meaningful(20), *_compaction(), _user("thanks"), _assistant("bye")]
    )
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]))

    # When gating
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then the window holds both sides of the compaction and not its summary
    assert job is not None
    assert len(sweep_mod.transcript.meaningful_messages(job.window)) == 22


def test_gate_sweeps_only_the_work_after_a_manual_sweep(tmp_path: Path) -> None:
    """Verify work done after a manual sweep is swept, and nothing before it."""
    # Given a manual sweep followed by a full session's worth of work
    store = store_at(tmp_path)
    t_file = tmp_path / "swept.jsonl"
    before, after = _meaningful(4), _meaningful(20)
    _write_transcript(t_file, [*before, *_manual_sweep_turn(), *after])
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]))

    # When gating
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then the job's window is the later work alone
    assert job is not None
    assert job.window == after


@pytest.mark.parametrize(
    ("sizes", "kept"),
    [
        pytest.param([100, 100, 100], [0, 1, 2], id="fits"),
        pytest.param([400, 400, 400], [1, 2], id="oldest dropped"),
        pytest.param([100, 5000, 100], [2], id="nothing older than a dropped message"),
        pytest.param([100, 5000], [1], id="newest always kept"),
    ],
)
def test_newest_messages_drops_the_oldest_over_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sizes: list[int], kept: list[int]
) -> None:
    """Verify a conversation too large for the model loses its start, on record, not its end."""
    # Given messages of the given sizes and a limit of 1000 characters
    hooks_log = capture_hooks_log(tmp_path)
    monkeypatch.setattr(sweep_mod, "CONVERSATION_CHAR_LIMIT", 1000)
    messages = [{"role": "user", "text": str(i) * size} for i, size in enumerate(sizes)]

    # When fitting them
    result = sweep_mod.newest_messages(messages)

    # Then an unbroken run of the newest remains, and the log says when any were dropped
    assert result == [messages[i] for i in kept]
    dropped = len(sizes) - len(kept)
    assert (f"dropped the oldest {dropped} of {len(sizes)}" in hooks_log_text(hooks_log)) is (
        dropped > 0
    )


def test_compose_fits_a_large_conversation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify the worker's prompt holds the newest messages of a conversation over the limit."""
    # Given a conversation twice the limit
    monkeypatch.setattr(sweep_mod, "CONVERSATION_CHAR_LIMIT", 1000)
    window = [_user("oldest " + "x" * 900), _user("newest " + "x" * 900)]

    # When composing the prompt
    vault = _FakeVault(_target_at(tmp_path / "vault"))
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]), vault=vault)
    _, prompt = sweep.compose(SweepJob(window=window, cwd=str(tmp_path), session_id="big"))

    # Then only the newest message is in it
    assert "newest xxx" in prompt
    assert "oldest xxx" not in prompt


def test_compose_drops_conversation_to_fit_a_large_memory_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a memory list past its allowance stays whole and the oldest messages make room."""
    monkeypatch.setattr(sweep_mod, "CONVERSATION_CHAR_LIMIT", 3000)
    monkeypatch.setattr(sweep_mod, "MEMORY_LIST_ALLOWANCE", 100)
    target = _target_at(tmp_path / "vault")
    sweep = Sweep(
        store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]), vault=_FakeVault(target)
    )
    window = [_user("oldest " + "x" * 900), _user("newest " + "x" * 900)]
    job = SweepJob(window=window, cwd=str(tmp_path), session_id="big")

    _, with_small_list = sweep.compose(job)
    target.backlog_path.write_text(f"- [S] {'y' * 2000} last word\n", encoding="utf-8")
    _, with_large_list = sweep.compose(job)

    assert "oldest xxx" in with_small_list
    assert "oldest xxx" not in with_large_list
    assert "newest xxx" in with_large_list
    assert "last word" in with_large_list


def test_gate_skips_a_subagent_event(tmp_path: Path) -> None:
    """Verify a hook that fires inside a subagent never sweeps the main conversation."""
    # Given a session long enough to sweep, and an event raised inside a subagent
    hooks_log = capture_hooks_log(tmp_path)
    t_file = tmp_path / "main.jsonl"
    _write_transcript(t_file, _meaningful(20))
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]))

    # When gating
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file), "agent_id": "a1"})

    # Then it is skipped with its own reason
    assert job is None
    assert "sweep skipped: subagent" in hooks_log_text(hooks_log)


@pytest.mark.parametrize(
    ("entrypoints", "swept"),
    [(("sdk-cli",), False), (("cli",), True), (("sdk-cli", "cli"), True), ((), True)],
)
def test_gate_skips_only_a_session_that_was_always_headless(
    tmp_path: Path, entrypoints: tuple[str, ...], swept: bool
) -> None:
    """Verify a `claude -p` run is skipped, unless a person later continued it."""
    # Given a long session whose entries came from the given entrypoints in turn
    hooks_log = capture_hooks_log(tmp_path)
    entries = _meaningful(20)
    if entrypoints:
        entries = [
            {**entry, "entrypoint": entrypoints[i % len(entrypoints)]}
            for i, entry in enumerate(entries)
        ]
    t_file = tmp_path / "session.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]))

    # When gating
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then only a wholly headless session is skipped
    assert (job is not None) is swept
    assert ("sweep skipped: headless session" in hooks_log_text(hooks_log)) is not swept


@pytest.mark.parametrize(
    ("value", "swept"), [("false", False), ("0", False), ("true", True), ("", True)]
)
def test_gate_obeys_the_sweep_variable(tmp_path: Path, value: str, swept: bool) -> None:
    """Verify whatever starts a session can turn its automatic sweep off, and only off."""
    # Given a long session started with the variable set
    hooks_log = capture_hooks_log(tmp_path)
    t_file = tmp_path / "lane.jsonl"
    _write_transcript(t_file, _meaningful(20))
    env = {"SESSIONMEMORY_SWEEP_ENABLED": value}
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]), env=env)

    # When gating
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then only an off value stops the sweep, and the log says what did
    reason = "sweep skipped: disabled by SESSIONMEMORY_SWEEP_ENABLED"
    assert (job is not None) is swept
    assert (reason in hooks_log_text(hooks_log)) is not swept


def test_run_job_without_a_runner_is_skipped(tmp_path: Path) -> None:
    """Verify a sweep built only to compose a prompt never runs a job."""
    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig())

    assert sweep._run_job(_job(cwd=str(tmp_path))) == []
    assert "sweep skipped: no runner" in hooks_log_text(hooks_log)


def test_gate_logs_a_below_threshold_skip_with_every_count(tmp_path: Path) -> None:
    """Verify a skipped session explains itself: each measure against its floor."""
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    t_file = tmp_path / "sparse.jsonl"
    _write_transcript(t_file, [_user("hi"), _assistant("yo")])
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    text = hooks_log_text(hooks_log)
    assert (
        "sweep skipped: below threshold (exchanges 2/5, user messages 1/3, user chars 2/200)"
        in text
    )


def test_gate_logs_a_missing_transcript(tmp_path: Path) -> None:
    """Verify a session with no transcript path and no saved pointer is named as such."""
    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]))
    sweep._gate({"cwd": str(tmp_path), "transcript_path": ""})
    assert "sweep skipped: no transcript" in hooks_log_text(hooks_log)


def test_gate_prefers_the_payload_session_id(tmp_path: Path) -> None:
    """Verify the job carries the session id the hook was handed, not only the transcript stem."""
    store = store_at(tmp_path)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, _meaningful(6))
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    job = sweep._gate(
        {"cwd": str(tmp_path), "transcript_path": str(t_file), "session_id": "from-payload"},
    )
    assert job is not None
    assert job.session_id == "from-payload"


def test_gate_above_threshold_returns_job(tmp_path: Path) -> None:
    """Verify gate returns a SweepJob carrying the window."""
    # Given a rich transcript (6 meaningful, threshold 5)
    store = store_at(tmp_path)
    entries = _meaningful(6)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    event = {"cwd": str(tmp_path / "proj"), "transcript_path": str(t_file)}
    # When gating
    result = sweep._gate(event)
    # Then a job covering all entries is returned
    assert result is not None
    assert result.cwd == str(tmp_path / "proj")
    assert len(result.window) == len(entries)


def test_gate_carries_the_online_link(tmp_path: Path) -> None:
    """Verify the job knows how to reach the session online."""
    # Given a bridged transcript above the threshold
    store = store_at(tmp_path)
    entries = [{"type": "bridge-session", "bridgeSessionId": "cse_01XYZ"}, *_meaningful(6)]
    t_file = tmp_path / "bridged.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    # Then the link is carried on the job
    assert result is not None
    assert result.session_url == "https://claude.ai/code/session_01XYZ"


def test_gate_carries_the_session_start(tmp_path: Path) -> None:
    """Verify the job knows when the session began, so its log can be named for it."""
    # Given a transcript whose first timestamped entry precedes the window
    store = store_at(tmp_path)
    entries = [{"type": "user", "timestamp": "2026-09-03T17:53:10.187Z"}, *_meaningful(6)]
    t_file = tmp_path / "timed.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    # Then the start is carried on the job
    assert result is not None
    assert result.started == "2026-09-03T17:53:10.187Z"


def test_gate_falls_back_to_transcript_pointer(tmp_path: Path) -> None:
    """Verify gate reads the saved pointer when the event transcript path is empty."""
    # Given a store with a saved transcript pointer
    store = store_at(tmp_path)
    entries = _meaningful(6)
    t_file = tmp_path / "session.jsonl"
    _write_transcript(t_file, entries)
    store.save_transcript_pointer(str(t_file))
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    # When gating with an empty event transcript path
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": ""})
    # Then the job is built from the pointer's transcript
    assert result is not None
    assert len(result.window) == len(entries)


def test_gate_rejects_a_session_the_human_barely_spoke_in(tmp_path: Path) -> None:
    """Verify a long agent monologue over one human message never earns a sweep."""
    # Given one human message answered at length, clearing the message-count floor
    store = store_at(tmp_path)
    t_file = tmp_path / "monologue.jsonl"
    entries = [_user("update my plugins")] + [_assistant("x" * 500) for _ in range(9)]
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    # Then the human's single message fails the substance floor
    assert result is None


def test_gate_rejects_a_session_of_terse_commands(tmp_path: Path) -> None:
    """Verify several one-word instructions do not add up to a loggable session."""
    # Given many short exchanges that clear both the count floors but say nothing
    store = store_at(tmp_path)
    t_file = tmp_path / "terse.jsonl"
    entries = [_user("ok"), _assistant("done")] * 6
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    # Then the character floor rejects it
    assert result is None


def test_gate_accepts_an_exploratory_session_with_no_commits(tmp_path: Path) -> None:
    """Verify substance, not committed work, is what earns a sweep."""
    # Given a genuine question-and-answer session that changed no code
    store = store_at(tmp_path)
    t_file = tmp_path / "explore.jsonl"
    entries = [
        _user("why does the Company model have so many edges? " + "explain more. " * 20),
        _assistant("Because every child model carries the FK."),
        _user("trace it for me and show the betweenness maths " + "in detail. " * 20),
        _assistant("Production-only betweenness drops to 0.0832."),
    ]
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=4, min_user_messages=2), _FakeRunner([]))
    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    # Then it is swept despite no commits
    assert result is not None


def test_gate_yields_a_job_while_another_sweep_holds_the_lock(tmp_path: Path) -> None:
    """Verify a running sweep never stops a later session from gating through."""
    # Given a rich transcript and another sweep holding the project's lock
    store = store_at(tmp_path)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, _meaningful(6))
    held = Lock(store.lock_path)
    assert held.acquire() is True
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    try:
        # When gating
        result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
        # Then a job is still returned, and the other holder keeps its lock
        assert result is not None
        assert in_progress(store) is True
    finally:
        held.release()


def test_gate_returns_none_on_an_unexpected_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the gate never raises when something inside it breaks."""
    # Given a rich transcript that would otherwise gate through
    store = store_at(tmp_path)
    entries = _meaningful(6)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))

    def _raise(_entries) -> None:
        message = "boom"
        raise RuntimeError(message)

    monkeypatch.setattr(sweep_mod.transcript, "window_since_manual_sweep", _raise)

    # When gating
    result = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then the error is swallowed
    assert result is None


def test_trigger_spawns_the_detached_worker_when_the_gate_yields_a_job(tmp_path: Path) -> None:
    """Verify trigger hands a gated job off to be spawned."""
    # Given a rich transcript that clears the gate
    store = store_at(tmp_path)
    entries = _meaningful(6)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    spawned: list[SweepJob] = []
    sweep._spawn_detached = lambda job: spawned.append(job) or True  # type: ignore[method-assign]

    # When triggering
    started = sweep.trigger({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then the gated job was handed to the spawn step, and the caller learns a worker started
    assert started is True
    assert len(spawned) == 1
    assert spawned[0].cwd == str(tmp_path)


def test_a_queued_sweep_reports_its_own_sessions_commits(tmp_path: Path) -> None:
    """Verify a sweep that waited still counts commits from where its own session started."""
    # Given a gated session that started at the first commit
    init_repo(tmp_path)
    store = store_at(tmp_path)
    store.save_base_commit(git("rev-parse", "HEAD", cwd=tmp_path))
    git("commit", "-q", "--allow-empty", "-m", "work of this session", cwd=tmp_path)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, _meaningful(20))
    vault = _FakeVault(_target_at(tmp_path / "vault"))
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]), vault)
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    assert job is not None

    # When another session starts before the sweep gets its turn
    store.save_base_commit(git("rev-parse", "HEAD", cwd=tmp_path))
    _, prompt = sweep.compose(job)

    # Then the prompt still lists this session's commit
    listed = prompt.rpartition("<changes>")[2].partition("</changes>")[0]
    assert "work of this session" in listed


def test_trigger_never_raises_when_the_gate_itself_blows_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    """Verify a hook calling trigger is never at risk from an internal sweep failure.

    The failure is forced inside the real `_gate`, not by replacing `_gate`
    itself, so `_gate`'s own error path actually runs.
    """
    # Given a rich transcript that would otherwise gate through, an internal
    # failure inside _gate, and _spawn_detached spied on so nothing forks
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    entries = _meaningful(6)
    t_file = tmp_path / "rich.jsonl"
    _write_transcript(t_file, entries)
    sweep = Sweep(store, SessionMemoryConfig(min_exchanges=5), _FakeRunner([]))
    spawn = mocker.patch.object(sweep, "_spawn_detached", autospec=True)

    def _raise(_entries) -> None:
        message = "boom"
        raise RuntimeError(message)

    monkeypatch.setattr(sweep_mod.transcript, "window_since_manual_sweep", _raise)

    # When triggering
    started = sweep.trigger({"cwd": str(tmp_path), "transcript_path": str(t_file)})

    # Then no worker is spawned, and the caller is told so
    assert started is False
    spawn.assert_not_called()
    assert "sweep gate failed" in hooks_log_text(hooks_log)
    assert "Traceback" in hooks_log_text(hooks_log)


# ---------------------------------------------------------------------------
# Sweep._git_context / _changes (real git subprocesses)
# ---------------------------------------------------------------------------


def test_git_context_reports_recent_commit_subjects(tmp_path: Path) -> None:
    """Verify _git_context surfaces recent commit history for the sweep prompt."""
    # Given a repo with one commit
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "--allow-empty",
            "-qm",
            "hello world",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    # When reading git context / Then the commit subject is present
    assert "hello world" in sweep_mod._git_context(str(tmp_path))


def test_git_context_returns_empty_when_git_cannot_run(tmp_path: Path) -> None:
    """Verify a cwd git cannot even chdir into yields '' rather than raising."""
    # Given a cwd that does not exist, so the subprocess itself cannot start
    missing = tmp_path / "does-not-exist"

    # When reading git context / Then it yields '' rather than raising
    assert sweep_mod._git_context(str(missing)) == ""


def test_changes_lists_commit_subjects_since_the_base(tmp_path: Path) -> None:
    """Verify _changes reports what happened in the repo since the session started."""
    # Given a repo whose base commit is recorded, then a second commit lands
    store = store_at(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "--allow-empty",
            "-qm",
            "base",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout.strip()
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=t@t",
            "-c",
            "user.name=t",
            "commit",
            "--allow-empty",
            "-qm",
            "second change",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]))

    # When listing changes since the base
    changes = sweep._changes(_job(cwd=str(tmp_path), base_commit=base))

    # Then the second commit's subject is reported
    assert "second change" in changes


def test_changes_returns_empty_when_git_cannot_run(tmp_path: Path) -> None:
    """Verify a base commit recorded but an unrunnable git yields '' rather than raising."""
    # Given a recorded base commit but a cwd that does not exist
    store = store_at(tmp_path)
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]))

    # When listing changes / Then it yields '' rather than raising
    changes = sweep._changes(_job(cwd=str(tmp_path / "does-not-exist"), base_commit="deadbeef"))

    assert changes == ""


# ---------------------------------------------------------------------------
# WriteGuard.validate_writes (containment + secret scrub)
# ---------------------------------------------------------------------------


def _target_at(root: Path, *, logs: Path | None = None) -> Target:
    """A vault target rooted at `root`, with its project folders created."""
    project = root / "projects" / "proj"
    (project / "learnings").mkdir(parents=True, exist_ok=True)
    logs_dir = logs if logs is not None else project / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return Target(
        project_dir=project,
        learnings_dir=project / "learnings",
        backlog_path=project / "backlog.md",
        logs_dir=logs_dir,
    )


def _job(*, cwd: str, session_id: str = "", base_commit: str = "") -> SweepJob:
    """A minimal SweepJob for tests that only exercise command/log composition."""
    return SweepJob(window=[], cwd=cwd, session_id=session_id, base_commit=base_commit)


@pytest.fixture
def sweep_factory(tmp_path: Path):
    """Build a Sweep with a throwaway store and no runner writes, for tests with no vault."""

    def _make() -> Sweep:
        return Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]))

    return _make


def _guard(sweep: Sweep) -> WriteGuard:
    """The write guard the worker would build for `sweep` once its vault resolved."""
    return WriteGuard(
        state_dir=sweep.store.state_dir,
        vault_root=sweep.vault.root if sweep.vault else None,
    )


def _sweep_with_data(tmp_path: Path) -> tuple[Sweep, Target]:
    store = store_at(tmp_path)
    target = _target_at(tmp_path / "vault")
    return Sweep(store, SessionMemoryConfig(), _FakeRunner([])), target


def test_validate_writes_escaped_file_quarantined(tmp_path: Path) -> None:
    """Verify a changed file outside every allowed root is quarantined, not deleted.

    Git has nothing to restore this path from (it is outside the vault
    entirely), and nothing snapshotted it before the run either, so there is no
    way to prove its content is safe to erase; it must survive somewhere.
    """
    # Given a file outside the vault
    sweep, target = _sweep_with_data(tmp_path)
    outside = tmp_path / "outside.md"
    outside.write_text("nope", encoding="utf-8")
    # When validating
    notes = _guard(sweep).validate_writes([str(outside)], target, Changes())
    # Then the file is gone from its original path, its content survives in
    # quarantine, and the note says so
    assert not outside.exists()
    assert notes == [f"escaped-quarantined: {outside}"]
    quarantined = list((sweep.store.state_dir / "quarantine").glob("*-outside.md"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "nope"


def test_validate_writes_rejects_a_sibling_project(tmp_path: Path) -> None:
    """Verify one session cannot write into another project's folder.

    The sibling note may predate this run and simply never have been
    committed, so it is quarantined rather than deleted: nothing here can tell
    a note this session created from one an earlier, uncommitted sweep left
    behind.
    """
    # Given a file written into a different project's vault folder
    sweep, target = _sweep_with_data(tmp_path)
    other = target.project_dir.parent / "other" / "learnings" / "x.md"
    other.parent.mkdir(parents=True)
    other.write_text("not mine", encoding="utf-8")
    # When validating
    notes = _guard(sweep).validate_writes([str(other)], target, Changes())
    # Then it is gone from the sibling project's folder, its content survives
    # in quarantine, and the note says so
    assert not other.exists()
    assert notes == [f"escaped-quarantined: {other}"]
    quarantined = list((sweep.store.state_dir / "quarantine").glob("*-x.md"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "not mine"


def test_validate_writes_anchors_a_relative_path_to_the_project(tmp_path: Path) -> None:
    """Verify a relative write is judged inside the vault, not against the worker's cwd."""
    # Given a note the agent reports by a path relative to the folder it ran in
    sweep, target = _sweep_with_data(tmp_path)
    written = target.project_dir / "learnings" / "rel.md"
    written.write_text("a learning", encoding="utf-8")
    # When validating
    notes = _guard(sweep).validate_writes(["learnings/rel.md"], target, Changes())
    # Then it is treated as contained and left alone
    assert written.exists()
    assert notes == []


def test_validate_writes_restores_a_tracked_escape(tmp_path: Path) -> None:
    """Verify an escaped edit to an existing vault note is restored, never deleted."""
    # Given a committed note outside this project's roots that the agent overwrote
    vault_root = tmp_path / "vault"
    target = _target_at(vault_root)
    tracked = vault_root / "global" / "shared.md"
    tracked.parent.mkdir(parents=True)
    tracked.write_text("the original", encoding="utf-8")
    git_env = clean_environ()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@e.com"],
        ["config", "user.name", "T"],
        ["add", "-A"],
        ["commit", "-qm", "seed"],
    ):
        subprocess.run(["git", *args], cwd=vault_root, check=True, capture_output=True, env=git_env)
    tracked.write_text("steered by injection", encoding="utf-8")
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _FakeRunner([]),
        _FakeVault(target, root=vault_root),
    )
    # When validating
    notes = _guard(sweep).validate_writes([str(tracked)], target, Changes())
    # Then the note survives with its committed content
    assert tracked.read_text(encoding="utf-8") == "the original"
    assert notes == [f"escaped-reverted: {tracked}"]


@pytest.mark.parametrize(
    ("name", "secret", "content"),
    [
        ("aws", "AKIAIOSFODNN7EXAMPLE", "key: {secret}"),
        ("github", "ghp_" + "a" * 36, "token: {secret}"),
        # Split so a secret scanner does not flag this file as holding a real key.
        (
            "pem",
            (
                "-----BEGIN RSA "
                "PRIVATE KEY-----\n"
                "MIIEowIBAAKCAQEAu1SU1LfVLPHCozMxH2Mo4lgOEePzNm0tRgeLYgJ\n"
                "-----END RSA "
                "PRIVATE KEY-----"
            ),
            "{secret}\n",
        ),
        ("apikey", "s3cr3tv4lu3" + "x" * 12, 'api_key = "{secret}"'),
    ],
)
def test_validate_writes_redacts_a_secret(
    tmp_path: Path, name: str, secret: str, content: str
) -> None:
    """Verify a credential written inside an allowed root is redacted in place."""
    # Given a note in the project folder containing a credential
    sweep, target = _sweep_with_data(tmp_path)
    written = target.project_dir / f"{name}.md"
    written.write_text(content.format(secret=secret), encoding="utf-8")
    # When validating
    notes = _guard(sweep).validate_writes([str(written)], target, Changes())
    # Then the secret is gone, the file remains, and the redaction is noted
    after = written.read_text(encoding="utf-8")
    assert secret not in after
    assert "«redacted-secret»" in after
    assert notes == [f"secret-redacted: {written}"]


def test_validate_writes_clean_file_untouched(tmp_path: Path) -> None:
    """Verify a clean file inside an allowed root is left byte-identical with no note."""
    # Given a clean note in the project folder
    sweep, target = _sweep_with_data(tmp_path)
    written = target.project_dir / "clean.md"
    written.write_text("nothing secret here", encoding="utf-8")
    # When validating
    notes = _guard(sweep).validate_writes([str(written)], target, Changes())
    # Then it is unchanged and unremarked
    assert written.read_text(encoding="utf-8") == "nothing secret here"
    assert notes == []


def test_validate_writes_missing_file_no_note(tmp_path: Path) -> None:
    """Verify a reported path that was never written produces no note."""
    # Given a path inside the project folder that does not exist
    sweep, target = _sweep_with_data(tmp_path)
    ghost = target.project_dir / "ghost.md"
    # When validating
    notes = _guard(sweep).validate_writes([str(ghost)], target, Changes())
    # Then nothing is reported
    assert notes == []


def test_validate_writes_reports_escaped_for_a_reported_but_nonexistent_path(
    tmp_path: Path,
) -> None:
    """Verify a reported path outside every root that was never actually written just reports escaped.

    There is nothing to restore from git (no vault) and nothing to quarantine
    (the path does not exist), so the only honest outcome is naming it escaped.
    """
    # Given a path outside every root that was reported changed but never written
    sweep, target = _sweep_with_data(tmp_path)
    ghost = tmp_path / "outside-ghost.md"

    # When validating writes
    notes = _guard(sweep).validate_writes([str(ghost)], target, Changes())

    # Then it is reported escaped, with nothing quarantined
    assert notes == [f"escaped: {ghost}"]
    assert not (sweep.store.state_dir / "quarantine").exists()


def test_revert_and_note_reports_unremovable_when_git_cannot_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a revert that cannot even spawn git is reported, not raised."""
    # Given a vault present and subprocess.run replaced with one that always raises
    sweep, target = _sweep_with_data(tmp_path)
    sweep.vault = _FakeVault(target, root=tmp_path / "vault")
    tracked = sweep.vault.root / "shared.md"

    def _raise(*_args, **_kwargs) -> None:
        message = "git executable vanished"
        raise OSError(message)

    monkeypatch.setattr(sweep_mod.subprocess, "run", _raise)

    # When reverting and noting the outcome
    note = _guard(sweep)._revert_and_note(tracked, str(tracked))

    # Then the failure is reported as unremovable rather than raised
    assert note.startswith(f"escaped-unremovable: {tracked}")


# ---------------------------------------------------------------------------
# Sweep._existing_log
# ---------------------------------------------------------------------------


def test_existing_log_returns_empty_when_the_logs_dir_cannot_be_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a logs directory that cannot be globbed fails open to ''."""
    # Given a sweep and Path.glob forced to always fail
    sweep, target = _sweep_with_data(tmp_path)

    def _raise(self, _pattern) -> None:
        message = "cannot list"
        raise OSError(message)

    monkeypatch.setattr(Path, "glob", _raise)

    # When reading the existing log / Then it fails open to ''
    assert sweep._existing_log(target, "abc123") == ""


def test_existing_log_skips_a_file_it_cannot_read(tmp_path: Path) -> None:
    """Verify a candidate log file that cannot be decoded is skipped, not fatal."""
    # Given one candidate log with undecodable bytes and one that matches the session
    sweep, target = _sweep_with_data(tmp_path)
    (target.logs_dir / "bad.md").write_bytes(b"\xff\xfe bad bytes")
    (target.logs_dir / "good.md").write_text("session_id: abc123\nthe body", encoding="utf-8")

    # When reading the existing log
    result = sweep._existing_log(target, "abc123")

    # Then the undecodable file is skipped and the matching one is returned
    assert "the body" in result


def test_existing_log_skips_files_for_a_different_session(tmp_path: Path) -> None:
    """Verify a log matching a different session_id is passed over for one that matches."""
    # Given one log for a different session and one for the requested session
    sweep, target = _sweep_with_data(tmp_path)
    (target.logs_dir / "a.md").write_text("session_id: other\nirrelevant", encoding="utf-8")
    (target.logs_dir / "b.md").write_text("session_id: abc123\nmine", encoding="utf-8")

    # When reading the existing log
    result = sweep._existing_log(target, "abc123")

    # Then only the matching session's log is returned
    assert "mine" in result


# ---------------------------------------------------------------------------
# Sweep._existing_memory
# ---------------------------------------------------------------------------


def test_existing_memory_without_a_learnings_directory(tmp_path: Path) -> None:
    """Verify a target whose learnings directory does not exist yields no learnings section."""
    # Given a target whose learnings directory does not exist
    sweep, target = _sweep_with_data(tmp_path)
    no_learnings = Target(
        project_dir=target.project_dir,
        learnings_dir=target.project_dir / "does-not-exist",
        backlog_path=target.backlog_path,
        logs_dir=target.logs_dir,
    )

    # When reading existing memory
    result = sweep._existing_memory(no_learnings)

    # Then no learnings section appears
    assert "learnings/" not in result


def test_existing_memory_lists_every_learning_and_backlog_item(tmp_path: Path) -> None:
    """Verify the sweep sees what each page and item is about, without its full text."""
    sweep, target = _sweep_with_data(tmp_path)
    target.backlog_path.write_text(
        "# Backlog\n\n## feat\n\n"
        "- [S] Show the import error - 2026-12-01 [#import]\n  - Seen on the upload page.\n"
        "- [M] Export invoices as CSV - 2026-12-02 [#export]\n",
        encoding="utf-8",
    )
    (target.learnings_dir / "a.md").write_text(
        "---\ntitle: Retries need jitter\nsummary: 'Fixed delays line up, so an outage''s\n"
        "  retries arrive together.'\n---\n\nbody text\n",
        encoding="utf-8",
    )

    lines = sweep._existing_memory(target).splitlines()

    assert (
        "- learnings/a.md: Retries need jitter | "
        "Fixed delays line up, so an outage's retries arrive together."
    ) in lines
    assert "### feat" in lines
    assert "- [S] Show the import error - 2026-12-01 [#import] (has detail)" in lines
    assert "- [M] Export invoices as CSV - 2026-12-02 [#export]" in lines
    assert not any("body text" in line or "upload page" in line for line in lines)


@pytest.mark.parametrize("content", [b"plain\n", b"\xff\xfe"], ids=["no frontmatter", "not utf-8"])
def test_existing_memory_lists_a_learning_it_cannot_read(tmp_path: Path, content: bytes) -> None:
    """Verify a page with no readable title still shows, so the sweep knows to open it."""
    sweep, target = _sweep_with_data(tmp_path)
    (target.learnings_dir / "a.md").write_bytes(content)

    assert "- learnings/a.md" in sweep._existing_memory(target).splitlines()


@pytest.mark.parametrize("content", ["", "\n \n"], ids=["empty", "blank lines"])
def test_existing_memory_accepts_a_backlog_with_no_text(tmp_path: Path, content: str) -> None:
    """Verify a backlog a person emptied lists no items instead of stopping the sweep."""
    sweep, target = _sweep_with_data(tmp_path)
    target.backlog_path.write_text(content, encoding="utf-8")

    assert sweep._existing_memory(target).splitlines()[-1] == "## backlog.md"


def test_existing_memory_leaves_out_sync_conflict_copies(tmp_path: Path) -> None:
    """Verify a sync tool's stale copy is not offered as a learning the sweep could refine."""
    sweep, target = _sweep_with_data(tmp_path)
    (target.learnings_dir / "a.sync-conflict-20261227-101010-ABCDEFG.md").write_text(
        "---\ntitle: Stale copy\n---\n", encoding="utf-8"
    )

    assert "Stale copy" not in sweep._existing_memory(target)


def test_existing_memory_has_no_size_limit(tmp_path: Path) -> None:
    """Verify the last page of a large field is listed, so no page can be duplicated unseen."""
    sweep, target = _sweep_with_data(tmp_path)
    for number in range(400):
        (target.learnings_dir / f"{number:03}.md").write_text(
            f"---\ntitle: Fact {number}\nsummary: {'s' * 200}\n---\n", encoding="utf-8"
        )

    assert "learnings/399.md: Fact 399" in sweep._existing_memory(target)


# ---------------------------------------------------------------------------
# WriteGuard.validate_writes (hash-derived: writes Bash made, never reported)
# ---------------------------------------------------------------------------


def test_a_secret_bash_wrote_into_the_project_dir_is_scrubbed(tmp_path, sweep_factory):
    """Verify a changed file is scrubbed even when no tool reported it."""
    target = _target_at(tmp_path / "vault")
    leaked = target.learnings_dir / "leak.md"
    leaked.write_text("token = 'ghp_" + "a" * 36 + "'", encoding="utf-8")

    notes = _guard(sweep_factory()).validate_writes(
        [], target, Changes(created=(leaked.resolve(),))
    )

    assert any(note.startswith("secret-redacted") for note in notes)
    assert "ghp_" not in leaked.read_text(encoding="utf-8")


def test_a_file_the_run_did_not_change_is_not_rescanned(tmp_path, sweep_factory):
    """Verify the hash pass skips files absent from the change set."""
    target = _target_at(tmp_path / "vault")
    old = target.learnings_dir / "old.md"
    old.write_text("token = 'ghp_" + "b" * 36 + "'", encoding="utf-8")

    notes = _guard(sweep_factory()).validate_writes([], target, Changes())

    assert notes == []


def test_a_binary_file_does_not_abort_the_scrub(tmp_path, sweep_factory):
    """Verify an undecodable file next to a leaking page is skipped, not fatal to the pass."""
    target = _target_at(tmp_path / "vault")
    binary = target.learnings_dir / "stub.bin"
    binary.write_bytes(b"\x00\x8a\xff")
    leaked = target.learnings_dir / "leak.md"
    leaked.write_text("token = 'ghp_" + "a" * 36 + "'", encoding="utf-8")

    notes = _guard(sweep_factory()).validate_writes(
        [], target, Changes(created=(binary.resolve(), leaked.resolve()))
    )

    assert any(note.startswith("secret-redacted") for note in notes)
    assert "ghp_" not in leaked.read_text(encoding="utf-8")


def test_validate_writes_names_each_deletion(tmp_path, sweep_factory):
    """Verify a deleted file is reported in the notes."""
    target = _target_at(tmp_path / "vault")
    gone = target.learnings_dir / "gone.md"

    notes = _guard(sweep_factory()).validate_writes([], target, Changes(deleted=(gone,)))

    assert notes == [f"deleted: {gone}"]


# ---------------------------------------------------------------------------
# Sweep._run_job (fake runner, never spawns real claude)
# ---------------------------------------------------------------------------


def _job_store(tmp_path: Path) -> Store:
    store = store_at(tmp_path)
    store.state_dir.mkdir(parents=True)
    return store


class _FakeVault:
    """A reachable vault, without a CLI on disk to spawn.

    Duck-typed rather than a VaultCLI subclass: the sweep only ever calls these
    methods and reads `cli`, so a stand-in keeps the run_job cases from
    depending on a real subprocess.
    """

    def __init__(self, target: Target, *, root: Path | None = None) -> None:
        self.target = target
        self.root = root or Path("/fake")
        self.cli = self.root / "bin" / "sessionmemory"
        self.command = str(self.cli)
        self.notes: list[str] = []

    def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
        return Lookup(
            {
                "slug": "proj",
                "project_dir": str(self.target.project_dir),
                "learnings": str(self.target.learnings_dir),
                "backlog": str(self.target.backlog_path),
                "logs": str(self.target.logs_dir),
            }
        )

    def commit(self, *, env: dict, note: str = "") -> CommitOutcome:
        self.notes.append(note)
        return CommitOutcome(sha="abc1234")


class _EnvSpyVault(_FakeVault):
    """A `_FakeVault` that records the env it was resolved with, for `_prepare` tests."""

    def __init__(self, target: Target) -> None:
        super().__init__(target)
        self.seen_env: dict | None = None

    def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
        self.seen_env = dict(env)
        return super().project_lookup(cwd=cwd, env=env, timeout=timeout)


def test_prepare_uses_the_threaded_env_not_a_fresh_os_environ_read(tmp_path: Path) -> None:
    """Verify _prepare resolves vault paths from the env run_sweep threaded in, not os.environ.

    run_sweep resolves the vault, which may come from `[vault] root` in the
    plugin config rather than the environment, using its own `env`, and pins
    that resolution into the env every agent command runs with. `_prepare`
    reading a fresh `os.environ` instead of the threaded value would silently
    drop that pin for any variable the caller's env carries that the process
    environment does not.
    """
    store = store_at(tmp_path)
    target = _target_at(tmp_path / "vault")
    vault = _EnvSpyVault(target)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _FakeRunner([]),
        vault,
        env={"SESSIONMEMORY_TEST_MARKER": "threaded"},
    )
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")

    sweep._prepare(job)

    assert vault.seen_env is not None
    assert vault.seen_env.get("SESSIONMEMORY_TEST_MARKER") == "threaded"


def test_prepare_skips_when_the_opening_folder_cannot_be_checked(tmp_path: Path) -> None:
    """Verify an unanswered exclusion check stops the sweep rather than risking a private one."""

    # Given a session that moved, and a CLI that times out on the folder it was opened in
    class _SlowVault(_FakeVault):
        def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
            if cwd.name == "opened":
                return Lookup(None, "project timed out after 120s")
            return super().project_lookup(cwd=cwd, env=env, timeout=timeout)

    vault = _SlowVault(_target_at(tmp_path / "vault"))
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]), vault)
    job = SweepJob(
        window=[], cwd=str(tmp_path), session_id="", opening_folder=str(tmp_path / "opened")
    )

    # When preparing / Then the sweep is skipped with that reason
    assert sweep._prepare(job) == "project timed out after 120s"


def test_prepare_returns_the_lookup_reason_for_an_unregistered_project(tmp_path: Path) -> None:
    """Verify _prepare skips a project the vault cannot resolve, naming why."""

    # Given a vault whose lookup reports the project as unregistered
    class _UnregisteredVault(_FakeVault):
        def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
            return Lookup(None, "project not registered")

    store = store_at(tmp_path)
    target = _target_at(tmp_path / "vault")
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]), _UnregisteredVault(target))
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")

    # When preparing / Then the reason is returned
    assert sweep._prepare(job) == "project not registered"


def test_a_session_that_left_an_excluded_folder_is_not_swept(tmp_path: Path) -> None:
    """Verify exclusion follows the folder a session was opened in, not the one it ended in."""
    private = tmp_path / "private"

    class _ExcludingVault(_FakeVault):
        def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
            if cwd == private:
                return Lookup(None, EXCLUDED_REASON)
            return super().project_lookup(cwd=cwd, env=env, timeout=timeout)

    # Given a session opened in an excluded folder that ended in another project
    first, *later = _meaningful(6)
    entries = [
        {**first, "cwd": str(private)},
        *({**entry, "cwd": str(tmp_path)} for entry in later),
    ]
    t_file = tmp_path / "moved.jsonl"
    _write_transcript(t_file, entries)
    vault = _ExcludingVault(_target_at(tmp_path / "vault"))
    config = SessionMemoryConfig(min_exchanges=5)
    sweep = Sweep(store_at(tmp_path), config, _FakeRunner([]), vault)
    job = sweep._gate({"cwd": str(tmp_path), "transcript_path": str(t_file)})
    assert job is not None

    # When preparing / Then nothing is written into the project it ended in
    assert sweep._prepare(job) == EXCLUDED_REASON


@pytest.mark.parametrize(
    ("folder_exists", "expected"), [(False, EXCLUDED_REASON), (True, None)], ids=["gone", "present"]
)
def test_an_excluded_session_is_remembered_once_its_folder_is_gone(
    tmp_path: Path, folder_exists: bool, expected: str | None
) -> None:
    """Verify a deleted worktree stays excluded, and a folder still there follows today's list."""
    # Given a session recorded as excluded, whose folder the CLI no longer matches
    env = {"XDG_STATE_HOME": str(tmp_path / "state")}
    opened = tmp_path / "worktree"
    if folder_exists:
        opened.mkdir()
    excluded_sessions.record("moved-1", env=env)
    vault = _FakeVault(_target_at(tmp_path / "vault"))
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]), vault, env=env)
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="moved-1", opening_folder=str(opened))
    # When preparing / Then only the folder that is gone relies on the record
    prepared = sweep._prepare(job)
    assert (prepared if isinstance(prepared, str) else None) == expected


def test_prepare_names_the_first_missing_key_when_the_paths_are_incomplete(tmp_path: Path) -> None:
    """Verify _prepare skips a payload missing a key Target.from_paths requires."""

    # Given a vault whose resolved paths are missing required keys
    class _IncompleteVault(_FakeVault):
        def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
            return Lookup({"slug": "demo", "project_dir": str(self.target.project_dir)})

    store = store_at(tmp_path)
    target = _target_at(tmp_path / "vault")
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]), _IncompleteVault(target))
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")

    # When preparing / Then the first absent key is named
    assert sweep._prepare(job) == "project payload lacked learnings"


class _RecordingRunner:
    """Captures the prompt it is handed so tests can assert on the sweep body."""

    def __init__(self) -> None:
        self.prompt: str | None = None
        self.extra_env: Mapping[str, str] | None = None

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        self.prompt = prompt
        self.extra_env = extra_env
        return RunResult(success=True, exit_code=0, changed_files=[], text="done", stderr="")


def test_run_job_prompt_carries_only_user_and_agent_text(tmp_path: Path) -> None:
    """Verify the sweep prompt body excludes thinking, tool calls, and tool results."""
    # Given a window with a user message and a rich assistant turn
    store = _job_store(tmp_path)
    runner = _RecordingRunner()
    sweep = Sweep(store, SessionMemoryConfig(), runner, _FakeVault(_target_at(tmp_path / "vault")))
    window = [
        _user("remember the threshold is five"),
        {
            "type": "assistant",
            "message": {
                "content": [
                    {"type": "thinking", "thinking": "PRIVATE-REASONING"},
                    {"type": "text", "text": "Noted, threshold is five."},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "secret-tool-call"}},
                ]
            },
        },
    ]
    job = SweepJob(window=window, cwd=str(tmp_path), session_id="")

    # When running the job
    sweep._run_job(job)

    # Then the prompt carries the human and agent text but none of the rest
    assert runner.prompt is not None
    assert "remember the threshold is five" in runner.prompt
    assert "Noted, threshold is five." in runner.prompt
    assert "PRIVATE-REASONING" not in runner.prompt
    assert "secret-tool-call" not in runner.prompt


def test_run_job_commit_carries_the_log_summary(tmp_path: Path) -> None:
    """Verify the commit note is the summary of this session's log."""
    store = _job_store(tmp_path)
    vault_target = _target_at(tmp_path / "vault")
    (vault_target.logs_dir / "2026-01-01-demo.md").write_text(
        "---\nid: x\nsession_id: abc\nsummary: Made the handler idempotent\n---\n\nbody\n",
        encoding="utf-8",
    )
    vault = _FakeVault(vault_target)
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]), vault)

    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="abc"))

    assert vault.notes == ["Made the handler idempotent"]


def test_frontmatter_value_unquotes_the_first_summary_line(tmp_path: Path) -> None:
    """Verify _frontmatter_value reads a quoted frontmatter summary and ignores body lines."""
    path = tmp_path / "log.md"
    path.write_text('---\nsummary: "Fixed it: done"\n---\n\nsummary: not this\n', encoding="utf-8")

    assert sweep_mod._frontmatter_value(path, "summary") == "Fixed it: done"
    assert sweep_mod._frontmatter_value(tmp_path / "missing.md", "summary") == ""


# Rendered by the CLI's own `frontmatter.serialize`, which wraps at 88 columns.
_WRAPPED_SUMMARIES = [
    (
        (
            "summary: Made the charge handler idempotent so retried webhooks never double-bill"
            " a customer,\n  and documented the key expiry window in the learnings\n"
        ),
        (
            "Made the charge handler idempotent so retried webhooks never double-bill a customer,"
            " and documented the key expiry window in the learnings"
        ),
    ),
    (
        (
            "summary: 'Fixed it: the handler now retries, and it''s idempotent across every"
            " webhook delivery\n  the provider sends after a timeout'\n"
        ),
        (
            "Fixed it: the handler now retries, and it's idempotent across every webhook delivery"
            " the provider sends after a timeout"
        ),
    ),
    (
        (
            'summary: "Tab\\there \\"quoted\\" and a long tail that keeps going on and on past'
            ' the eighty-eight\\\n  \\ column width limit"\n'
        ),
        (
            'Tab here "quoted" and a long tail that keeps going on and on past the eighty-eight'
            " column width limit"
        ),
    ),
]


@pytest.mark.parametrize(("summary_yaml", "expected"), _WRAPPED_SUMMARIES)
def test_frontmatter_value_folds_a_wrapped_summary(
    tmp_path: Path, summary_yaml: str, expected: str
) -> None:
    """Verify a summary the CLI wrapped onto continuation lines is read whole and unquoted."""
    # Given a log whose summary the serializer folded across lines
    path = tmp_path / "log.md"
    path.write_text(
        f"---\ntitle: t\n{summary_yaml}session_id: abc\n---\n\nbody\n", encoding="utf-8"
    )
    # When reading the summary / Then the whole sentence comes back on one line
    assert sweep_mod._frontmatter_value(path, "summary") == expected


def test_frontmatter_value_matches_the_cli_serializer(tmp_path: Path) -> None:
    """Verify every wrapped form the CLI's serializer produces reads back to the original."""
    summaries = [expected for _, expected in _WRAPPED_SUMMARIES]
    for index, summary in enumerate(summaries):
        # Given a log written by the CLI's own serializer
        path = tmp_path / f"log-{index}.md"
        path.write_text(
            serialize({"summary": summary, "session_id": "s"}, "body"), encoding="utf-8"
        )
        # When reading the summary / Then it round-trips
        assert sweep_mod._frontmatter_value(path, "summary") == summary


# (summary as written, summary as a commit body shows it). Each needs an escape or a
# line break the serializer emits only for a character outside printable ASCII.
_ESCAPED_SUMMARIES = [
    ("ship it \U0001f600 now\a", "ship it \U0001f600 now"),
    ("\ufeffbom at the start", "bom at the start"),
    ("ring the \a bell", "ring the bell"),
    ("line\u2028separated", "line separated"),
    ("para\u2029graph", "para graph"),
    (
        "a long one " * 8 + "\u2028 then more " * 5,
        "a long one " * 7 + "a long one" + " then more" * 5,
    ),
    (
        "x" * 80 + " \U0001f600 \a and more words to wrap past the width",
        "x" * 80 + " \U0001f600 and more words to wrap past the width",
    ),
    ("nul \x00 esc \x1b del \x7f nel \x85 nbsp \xa0 ok", "nul esc del nel nbsp ok"),
    ("two\n\nparagraphs\ttabbed", "two paragraphs tabbed"),
]


@pytest.mark.parametrize(("summary", "expected"), _ESCAPED_SUMMARIES)
def test_frontmatter_value_decodes_every_yaml_escape(
    tmp_path: Path, summary: str, expected: str
) -> None:
    """Verify a summary the CLI escaped reads back decoded, on one line, with no raw escape."""
    # Given a log written by the CLI's own serializer
    path = tmp_path / "log.md"
    path.write_text(serialize({"summary": summary, "session_id": "s"}, "body"), encoding="utf-8")
    # When reading the summary
    folded = sweep_mod._frontmatter_value(path, "summary")
    # Then every escape is decoded and every control character is gone
    assert folded == expected
    assert "\\" not in folded
    assert all(ch == " " or ch.isprintable() for ch in folded)


@pytest.mark.parametrize(
    ("escape", "char"),
    [
        ("\\0", "\x00"),
        ("\\a", "\a"),
        ("\\b", "\b"),
        ("\\t", "\t"),
        ("\\n", "\n"),
        ("\\v", "\v"),
        ("\\f", "\f"),
        ("\\r", "\r"),
        ("\\e", "\x1b"),
        ("\\ ", " "),
        ('\\"', '"'),
        ("\\/", "/"),
        ("\\\\", "\\"),
        ("\\N", "\x85"),
        ("\\_", "\xa0"),
        ("\\L", "\u2028"),
        ("\\P", "\u2029"),
        ("\\x41", "A"),
        ("\\u00e9", "\u00e9"),
        ("\\U0001F600", "\U0001f600"),
    ],
)
def test_decode_double_quoted_handles_each_escape(escape: str, char: str) -> None:
    """Verify each YAML double-quoted escape decodes to its character."""
    # When decoding a value holding the escape / Then it becomes the character
    assert sweep_mod._decode_double_quoted(f"a{escape}b") == f"a{char}b"


def test_run_job_clean_write_logs_and_releases_lock(tmp_path: Path) -> None:
    """Verify run_job validates writes, commits, logs, and releases the lock on a clean run."""
    # Given a store with a clean target file
    hooks_log = capture_hooks_log(tmp_path)
    store = _job_store(tmp_path)
    vault_target = _target_at(tmp_path / "vault")
    written = vault_target.project_dir / "memory.md"
    written.write_text("clean memory content", encoding="utf-8")
    sweep = Sweep(
        store, SessionMemoryConfig(), _FakeRunner([str(written)]), _FakeVault(vault_target)
    )
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")
    # When running the job
    notes = sweep._run_job(job)
    # Then the clean file yields no remediation notes beyond the commit record,
    # the log is written, and the lock is freed
    assert notes == ["committed abc1234"]
    assert "sweep finished" in hooks_log_text(hooks_log)
    assert not in_progress(store)


def test_run_job_notes_a_skipped_commit(tmp_path: Path) -> None:
    """Verify a vault that commits nothing (e.g. a clean tree already) is noted as skipped."""

    # Given a vault whose commit call returns None
    class _NoCommitVault(_FakeVault):
        def commit(self, *, env: dict, note: str = "") -> CommitOutcome:
            return CommitOutcome(reason="clean")

    store = _job_store(tmp_path)
    vault_target = _target_at(tmp_path / "vault")
    written = vault_target.project_dir / "memory.md"
    written.write_text("clean memory content", encoding="utf-8")
    sweep = Sweep(
        store, SessionMemoryConfig(), _FakeRunner([str(written)]), _NoCommitVault(vault_target)
    )
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")

    # When running the job
    notes = sweep._run_job(job)

    # Then the run notes the skip rather than a sha
    assert notes == ["commit skipped: clean"]


def test_run_job_skips_its_commit_while_another_projects_sweep_runs(tmp_path: Path) -> None:
    """Verify a worker leaves the vault commit to another sweep still writing."""
    # Given another project's sweep lock held under this machine's state root
    env = {"XDG_STATE_HOME": str(tmp_path / "xdg")}
    other = Lock(_project_lock(env, "other"))
    assert other.acquire() is True
    vault = _FakeVault(_target_at(tmp_path / "vault"))
    sweep = Sweep(_job_store(tmp_path), SessionMemoryConfig(), _FakeRunner([]), vault, env=env)
    try:
        # When this project's worker finishes
        notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))
    finally:
        other.release()
    # Then it does not commit, since the other worker commits the whole vault when it ends
    assert vault.notes == []
    assert notes == ["commit skipped: another sweep in progress"]


def test_run_job_commits_when_only_its_own_lock_is_held(tmp_path: Path) -> None:
    """Verify a worker's own lock under the state root never blocks its commit."""
    # Given a store that lives under the state root the worker probes
    env = {"XDG_STATE_HOME": str(tmp_path / "xdg")}
    store = Store(key="k", state_dir=_project_lock(env, "self").parent)
    vault = _FakeVault(_target_at(tmp_path / "vault"))
    sweep = Sweep(store, SessionMemoryConfig(), _FakeRunner([]), vault, env=env)
    # When the worker runs, holding its own lock throughout
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))
    # Then it commits
    assert notes == ["committed abc1234"]


def test_run_job_escaped_write_quarantined_and_lock_released(tmp_path: Path) -> None:
    """Verify run_job quarantines a write outside the project dir and still releases the lock."""
    # Given a runner that reports a file written outside the project dir
    store = _job_store(tmp_path)
    vault_target = _target_at(tmp_path / "vault")
    outside = tmp_path / "outside.md"
    outside.write_text("nope", encoding="utf-8")
    sweep = Sweep(
        store, SessionMemoryConfig(), _FakeRunner([str(outside)]), _FakeVault(vault_target)
    )
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")
    # When running the job
    notes = sweep._run_job(job)
    # Then the escaped file is gone from its original path, its content
    # survives in quarantine, the commit is still recorded, and the lock is
    # released
    assert not outside.exists()
    assert notes == [f"escaped-quarantined: {outside}", "committed abc1234"]
    assert not in_progress(store)
    quarantined = list((store.state_dir / "quarantine").glob("*-outside.md"))
    assert len(quarantined) == 1
    assert quarantined[0].read_text(encoding="utf-8") == "nope"


def test_run_job_releases_lock_on_runner_failure(tmp_path: Path) -> None:
    """Verify run_job releases the lock even when the runner raises."""
    # Given a runner that always raises

    class _Exploding:
        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            msg = "boom"
            raise RuntimeError(msg)

    store = _job_store(tmp_path)
    sweep = Sweep(store, SessionMemoryConfig(), _Exploding())
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")
    # When running the job
    notes = sweep._run_job(job)
    # Then it returns no notes and the lock is still released
    assert notes == []
    assert not in_progress(store)


def test_run_job_returns_empty_and_releases_lock_when_the_agent_run_itself_raises(
    tmp_path: Path,
) -> None:
    """Verify an exception raised after prepare succeeds is still swallowed and the lock freed.

    Unlike the case above, a vault is present so `_prepare` succeeds and the
    exploding runner is actually reached, exercising the broad `except
    Exception` around the whole run rather than short-circuiting on no-vault.
    """

    # Given a vault present (so _prepare succeeds) and a runner that raises
    class _Exploding:
        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            msg = "boom"
            raise RuntimeError(msg)

    store = _job_store(tmp_path)
    vault_target = _target_at(tmp_path / "vault")
    sweep = Sweep(store, SessionMemoryConfig(), _Exploding(), _FakeVault(vault_target))
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="sess-boom")

    # When running the job
    notes = sweep._run_job(job)

    # Then the failure is swallowed and the lock is still released
    assert notes == []
    assert not in_progress(store)


def test_run_job_waits_for_a_held_lock_then_runs(tmp_path: Path) -> None:
    """Verify a sweep queued behind another waits for its lock, then runs."""
    # Given another sweep holding the lock, released during the first wait
    hooks_log = capture_hooks_log(tmp_path)
    store = _job_store(tmp_path)
    held = Lock(store.lock_path)
    assert held.acquire() is True
    waits: list[float] = []

    def _sleep(seconds: float) -> None:
        waits.append(seconds)
        held.release()

    runner = _RecordingRunner()
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        runner,
        _FakeVault(_target_at(tmp_path / "vault")),
        sleep=_sleep,
    )
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")

    # When running the job
    sweep._run_job(job)

    # Then it waited once, ran, and logged the queue and dequeue
    assert waits == [sweep_mod.QUEUE_POLL]
    assert runner.prompt is not None
    text = hooks_log_text(hooks_log)
    assert "sweep queued" in text
    assert "sweep dequeued after about 5s" in text


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        (SessionMemoryConfig(), 3600.0),
        (SessionMemoryConfig(sweep_timeout=3000), 12480.0),
    ],
)
def test_queue_wait_scales_with_the_sweep_timeout(
    config: SessionMemoryConfig, expected: float
) -> None:
    """Verify the queue wait covers several queued sweeps and never drops below an hour."""
    # When computing the wait / Then it is the floor or four sweeps' worth, whichever is longer
    assert sweep_mod.queue_wait(config) == expected


def test_run_job_queue_wait_follows_the_configured_timeout(tmp_path: Path) -> None:
    """Verify a queued worker keeps polling for as long as its configured timeout allows."""
    # Given a lock held for the whole run and a sweep timeout of 3000 seconds
    store = _job_store(tmp_path)
    held = Lock(store.lock_path)
    assert held.acquire() is True
    waits: list[float] = []
    sweep = Sweep(
        store,
        SessionMemoryConfig(sweep_timeout=3000),
        _RecordingRunner(),
        _FakeVault(_target_at(tmp_path / "vault")),
        sleep=waits.append,
    )
    try:
        # When running the job
        sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))
    finally:
        held.release()
    # Then it polled every 5 seconds for 12480 seconds
    assert sum(waits) == 12480.0
    assert set(waits) == {sweep_mod.QUEUE_POLL}


def test_run_job_gives_up_after_the_queue_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a sweep whose lock never frees gives up after the queue wait and never runs."""
    # Given a lock held for the whole run and a short queue wait
    monkeypatch.setattr(sweep_mod, "queue_wait", lambda _config: 10.0)
    hooks_log = capture_hooks_log(tmp_path)
    store = _job_store(tmp_path)
    held = Lock(store.lock_path)
    assert held.acquire() is True
    runner = _RecordingRunner()
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        runner,
        _FakeVault(_target_at(tmp_path / "vault")),
        sleep=lambda _: None,
    )
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="")

    try:
        # When running the job
        notes = sweep._run_job(job)
        # Then it gives up without running, and the holder keeps its lock
        assert notes == []
        assert runner.prompt is None
        assert in_progress(store) is True
    finally:
        held.release()
    assert re.search(r"WARNING.*lock still held after 10s", hooks_log_text(hooks_log))


def test_run_job_releases_the_lock_it_took(tmp_path: Path) -> None:
    """Verify a finished sweep leaves the lock free for the next one."""
    # Given a free lock
    store = _job_store(tmp_path)
    sweep = Sweep(
        store, SessionMemoryConfig(), _RecordingRunner(), _FakeVault(_target_at(tmp_path / "vault"))
    )
    # When running the job
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))
    # Then no sweep is in progress
    assert not in_progress(store)


def test_render_inlines_capture_criteria() -> None:
    """Verify every placeholder the sweep supplies is substituted, leaving no literal `{{name}}`."""
    # Given the sweep template and its criteria fragment
    # When the prompt is rendered
    rendered = sweep_mod._render_template(
        sweep_mod.PROMPT_PATH,
        transcript="[]",
        existing_memory="",
        git_context="",
        capture_criteria=sweep_mod.CRITERIA_PATH.read_text(encoding="utf-8"),
        vault_cli="/v/bin/sessionmemory",
        repo="/repo",
        log_command="/v/bin/sessionmemory write-log --session-id s --title t --cwd /repo",
        nothing_sentinel=sweep_mod.NOTHING_TO_RECORD,
        changes="",
        existing_log="",
    )
    # Then the criteria text is present and no placeholder remains
    assert "The three-gate test" in rendered
    assert "{{capture_criteria}}" not in rendered
    # Then a literal "{{name}}" never reaches the model as an instruction it cannot follow.
    assert "{{" not in rendered


def test_run_job_logs_a_successful_sweep_under_the_worker_name(tmp_path: Path) -> None:
    """Verify the worker relabels itself `sweep` and reports the files and the commit."""
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    target = _target_at(tmp_path / "vault")
    written = target.logs_dir / "note.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: written.write_text("clean", encoding="utf-8")),
        _FakeVault(target),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-123"))
    (line,) = [x for x in hooks_log_text(hooks_log).splitlines() if "sweep finished" in x]
    assert (
        "INFO  [sweep       ] demo: sweep finished: ok, 1 created, 0 modified, 0 deleted, committed abc1234 (session=sess-123)"
        in line
    )


def test_run_job_logs_a_failed_sweep_with_the_exit_code_and_stderr(tmp_path: Path) -> None:
    """Verify a failed run is distinguishable from one never attempted, and names the cause."""

    class _FailingRunner:
        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            return RunResult(
                success=False,
                exit_code=-3,
                changed_files=[],
                text="",
                stderr="claude CLI not found",
            )

    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _FailingRunner(),
        _FakeVault(_target_at(tmp_path / "vault")),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="fail-001"))
    text = hooks_log_text(hooks_log)
    assert (
        "ERROR [sweep       ] demo: sweep failed: claude exited -3 (stderr: claude CLI not found),"
        " 0 created, 0 modified, 0 deleted, committed abc1234 (session=fail-001)" in text
    )


def test_run_job_logs_the_result_text_of_a_failed_run(tmp_path: Path) -> None:
    """Verify a failed run logs the result text beside the stderr tail."""

    class _FailingRunner:
        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            return RunResult(
                success=False,
                exit_code=1,
                changed_files=[],
                text="Invalid API key",
                stderr="⚠ claude.ai connectors are disabled because ANTHROPIC_API_KEY is set",
            )

    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _FailingRunner(),
        _FakeVault(_target_at(tmp_path / "vault")),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="fail-002"))
    text = hooks_log_text(hooks_log)
    assert "Invalid API key" in text
    assert "stderr: ⚠ claude.ai connectors are disabled" in text


def _failed_run_log(tmp_path: Path, *, text: str, stderr: str, session: str) -> str:
    class _FailingRunner:
        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            return RunResult(success=False, exit_code=1, changed_files=[], text=text, stderr=stderr)

    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _FailingRunner(),
        _FakeVault(_target_at(tmp_path / "vault")),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=session))
    return hooks_log_text(hooks_log)


def test_run_job_logs_only_the_result_text_when_stderr_is_empty(tmp_path: Path) -> None:
    """Verify a failed run with no stderr logs the result text without a stderr label."""
    text = _failed_run_log(tmp_path, text="Invalid API key", stderr="", session="f-3")
    assert "claude exited 1 (Invalid API key), 0 created" in text


def test_run_job_logs_no_output_when_a_failed_run_says_nothing(tmp_path: Path) -> None:
    """Verify a failed run with neither result text nor stderr still names the gap."""
    text = _failed_run_log(tmp_path, text="", stderr="", session="f-4")
    assert "claude exited 1 (no output), 0 created" in text


def test_run_job_logs_a_multiline_failure_on_one_line(tmp_path: Path) -> None:
    """Verify newlines in the result text and stderr never split the log line."""
    text = _failed_run_log(tmp_path, text="bad\nkey\n", stderr="a\nb", session="f-5")
    assert "claude exited 1 (bad key; stderr: a b), 0 created" in text


def test_run_job_logs_what_a_failed_run_wrote_and_committed(tmp_path: Path) -> None:
    """Verify a failed run still reports its writes, its notes, and the commit outcome."""

    # Given a run that writes a malformed learning and then exits non-zero
    class _WriteThenFail:
        def __init__(self, page: Path) -> None:
            self.page = page

        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            self.page.write_text("no frontmatter\n", encoding="utf-8")
            return RunResult(success=False, exit_code=2, changed_files=[], text="", stderr="")

    hooks_log = capture_hooks_log(tmp_path)
    target = _target_at(tmp_path / "vault")
    page = target.learnings_dir / "half-done.md"
    sweep = Sweep(
        _job_store(tmp_path), SessionMemoryConfig(), _WriteThenFail(page), _FakeVault(target)
    )
    # When the worker finishes
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="f-6"))
    # Then the error line names the change counts, the commit, and the notes
    (line,) = [x for x in hooks_log_text(hooks_log).splitlines() if "sweep failed" in x]
    assert (
        "sweep failed: claude exited 2 (no output), 1 created, 0 modified, 0 deleted,"
        " committed abc1234 (notes: malformed-quarantined: "
    ) in line
    assert "(no frontmatter)) (session=f-6)" in line


def test_run_job_without_a_vault_logs_the_skip(tmp_path: Path) -> None:
    """Verify an unreachable vault leaves a trace rather than a session vanishing silently."""
    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(store_at(tmp_path), SessionMemoryConfig(), _FakeRunner([]))
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-novault"))
    assert (
        "sweep skipped: no CLI: neither PATH nor the plugin shim (session=sess-nov)"
        in hooks_log_text(hooks_log)
    )


def test_run_job_records_the_decline_when_the_model_found_nothing(tmp_path: Path) -> None:
    """Verify a model that chose not to record is logged as a success that wrote nothing."""
    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _TextRunner(f"Nothing durable here.\n{sweep_mod.NOTHING_TO_RECORD}"),
        _FakeVault(_target_at(tmp_path / "vault")),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-quiet"))
    text = hooks_log_text(hooks_log)
    assert (
        "sweep finished: ok, 0 created, 0 modified, 0 deleted, committed abc1234 (notes: nothing to record)"
        in text
    )


def test_run_job_logs_a_crash_inside_the_worker(tmp_path: Path) -> None:
    """Verify an exception the worker swallows is on record with its traceback."""

    class _ExplodingRunner:
        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:
            message = "kaboom"
            raise RuntimeError(message)

    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _ExplodingRunner(),
        _FakeVault(_target_at(tmp_path / "vault")),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-crash"))
    text = hooks_log_text(hooks_log)
    assert "sweep worker failed" in text
    assert "RuntimeError: kaboom" in text


def test_run_job_scrubs_a_file_written_through_bash(tmp_path: Path) -> None:
    """Verify a secret written without a tool report is redacted after the run."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    leaked = target.logs_dir / "leak.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: leaked.write_text("token: ghp_" + "a" * 36, encoding="utf-8")),
        _FakeVault(target),
    )

    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-bash"))

    assert "ghp_" not in leaked.read_text(encoding="utf-8")


def test_run_job_reports_created_modified_and_deleted(tmp_path: Path) -> None:
    """Verify the result line counts each kind of change and a deletion is noted, not undone."""
    hooks_log = capture_hooks_log(tmp_path)
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    edited = target.learnings_dir / "edited.md"
    edited.write_text("before", encoding="utf-8")
    doomed = target.learnings_dir / "doomed.md"
    doomed.write_text("bye", encoding="utf-8")
    created = target.learnings_dir / "created.md"

    def _act() -> None:
        created.write_text("new", encoding="utf-8")
        edited.write_text("after", encoding="utf-8")
        doomed.unlink()

    sweep = Sweep(store, SessionMemoryConfig(), _WritingRunner(_act), _FakeVault(target))

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-cmd"))

    text = hooks_log_text(hooks_log)
    assert "1 created, 1 modified, 1 deleted" in text
    assert f"deleted: {doomed.resolve()}" in notes
    assert not doomed.exists()


def test_run_job_scrubs_but_keeps_a_concurrent_edit(tmp_path: Path) -> None:
    """Verify an unreported edit to an existing spec is scrubbed in place, not reverted."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    spec = target.project_dir / "specs" / "design.md"
    spec.parent.mkdir()
    spec.write_text("original", encoding="utf-8")
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: spec.write_text("edited key: ghp_" + "c" * 36, encoding="utf-8")),
        _FakeVault(target),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-conc"))

    assert spec.exists()
    assert "«redacted-secret»" in spec.read_text(encoding="utf-8")
    assert f"secret-redacted: {spec.resolve()}" in notes
    assert not any(
        n.startswith(("escaped", "quarantined")) and str(spec.resolve()) in n for n in notes
    )


def test_run_job_leaves_the_target_of_a_new_symlink_alone(tmp_path: Path) -> None:
    """Verify a symlink created during the run never moves or edits the file it points at."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    outside = tmp_path / "outside.md"
    outside.write_text("token: ghp_" + "d" * 36, encoding="utf-8")
    link = target.learnings_dir / "x.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: link.symlink_to(outside)),
        _FakeVault(target),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-link"))

    assert outside.read_text(encoding="utf-8") == "token: ghp_" + "d" * 36
    assert not any("escaped" in n or "quarantined" in n for n in notes)
    assert not (store.state_dir / "quarantine").exists()


# ---------------------------------------------------------------------------
# Sweep gate 2: the model decides whether the session is worth recording at all
# ---------------------------------------------------------------------------


class _TextRunner:
    """A runner that returns a caller-supplied final text, for the log-decision cases."""

    def __init__(self, text: str, *, changed_files: list[str] | None = None) -> None:
        self.text = text
        self.changed_files = changed_files or []
        self.prompt: str | None = None

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        self.prompt = prompt
        return RunResult(
            success=True,
            exit_code=0,
            changed_files=list(self.changed_files),
            text=self.text,
            stderr="",
        )


def test_run_job_prompt_carries_a_ready_to_run_log_command(tmp_path: Path) -> None:
    """Verify the model is handed the composed command, so it invents no CLI arguments."""
    # Given a session ready to be swept
    store = _job_store(tmp_path)
    runner = _RecordingRunner()
    sweep = Sweep(store, SessionMemoryConfig(), runner, _FakeVault(_target_at(tmp_path / "vault")))
    # When the job runs
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-xyz"))
    # Then the prompt carries the CLI path and every argument already resolved
    assert runner.prompt is not None
    assert "bin/sessionmemory write-log" in runner.prompt
    assert "--session-id sess-xyz" in runner.prompt


def test_run_job_log_command_names_the_link(tmp_path: Path) -> None:
    """Verify the composed log command passes the online link."""
    store = _job_store(tmp_path)
    runner = _RecordingRunner()
    sweep = Sweep(store, SessionMemoryConfig(), runner, _FakeVault(_target_at(tmp_path / "vault")))

    sweep._run_job(
        SweepJob(
            window=[],
            cwd=str(tmp_path),
            session_id="sess-xyz",
            session_url="https://claude.ai/code/session_01XYZ",
        )
    )

    assert runner.prompt is not None
    assert "--url https://claude.ai/code/session_01XYZ" in runner.prompt


def test_run_job_log_command_omits_what_the_session_lacks(tmp_path: Path) -> None:
    """Verify an unbridged session's command carries no empty --url."""
    store = _job_store(tmp_path)
    runner = _RecordingRunner()
    sweep = Sweep(store, SessionMemoryConfig(), runner, _FakeVault(_target_at(tmp_path / "vault")))

    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-xyz"))

    assert runner.prompt is not None
    assert "--url" not in runner.prompt


def test_run_job_does_not_record_a_productive_sweep_as_empty(tmp_path: Path) -> None:
    """Verify an ordinary sweep is never mislabelled as having recorded nothing."""
    # Given a model that wrote a log and said so
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _TextRunner("Wrote the session log and one learning."),
        _FakeVault(_target_at(tmp_path / "vault")),
    )
    # When the job runs
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-loud"))
    # Then no decline is recorded
    assert "nothing to record" not in hooks_log_text(hooks_log)


def test_run_job_ignores_the_sentinel_when_the_model_actually_wrote(tmp_path: Path) -> None:
    """Verify a sweep that wrote notes is never logged as having recorded nothing.

    The sentinel is part of the prompt the agent summarizes, so it can surface in
    the final text of a run that did its job.
    """
    # Given a model that wrote a note and still echoed the sentinel
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    target = _target_at(tmp_path / "vault")
    written = target.project_dir / "note.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(
            lambda: written.write_text("real content", encoding="utf-8"),
            text=f"Considered {sweep_mod.NOTHING_TO_RECORD} and wrote anyway.",
        ),
        _FakeVault(target),
    )
    # When the job runs
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-mixed"))
    # Then the write outranks the sentinel
    assert "nothing to record" not in hooks_log_text(hooks_log)


def test_run_sweep_pins_the_resolved_vault_root_for_the_agent(tmp_path: Path, monkeypatch) -> None:
    """Verify a vault found via config, not the environment, still reaches the agent's CLI."""
    # Given a vault reachable only through the plugin config
    root = tmp_path / "vault-root"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "sessionmemory").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (root / "_system").mkdir(parents=True)
    (root / "_system" / "vault.toml").write_text("", encoding="utf-8")
    (tmp_path / "home" / ".claude").mkdir(parents=True)
    (tmp_path / "home" / ".claude" / "sessionmemory.toml").write_text(
        f'[vault]\nroot = "{root}"\n', encoding="utf-8"
    )
    captured: dict[str, object] = {}

    class _Spy:
        def __init__(self, **kwargs: object) -> None:
            captured.update(kwargs)

        def run(
            self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
        ) -> RunResult:  # pragma: no cover - never gated in
            raise AssertionError

    def _fake_home() -> Path:
        return tmp_path / "home"

    monkeypatch.setattr(sweep_mod, "ClaudeRunner", _Spy)
    monkeypatch.setattr(Path, "home", staticmethod(_fake_home))
    # When the sweep is wired up
    sweep_mod.run_sweep({"cwd": str(tmp_path)}, env={"XDG_STATE_HOME": str(tmp_path / "state")})
    # Then the runner carries the root the CLI can only read from its environment
    assert captured["extra_env"] == {sweep_mod.ROOT_ENV: str(root)}


def test_run_sweep_builds_the_runner_with_the_configured_timeout(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    """Verify the sweep's runner is constructed with the configured timeout."""
    # Given a located vault and a config with a custom timeout
    root = tmp_path / "vault-root"
    (root / "_system").mkdir(parents=True)
    (root / "_system" / "vault.toml").write_text("", encoding="utf-8")
    runner_cls = mocker.patch.object(sweep_mod, "ClaudeRunner", autospec=True)
    # When the sweep is wired up
    sweep_mod.run_sweep(
        {"cwd": str(tmp_path), "transcript_path": ""},
        env={"XDG_STATE_HOME": str(tmp_path / "state"), sweep_mod.ROOT_ENV: str(root)},
        store=store_at(tmp_path),
        config=SessionMemoryConfig(sweep_timeout=42),
    )
    # Then the runner got that timeout
    assert runner_cls.call_args.kwargs["timeout"] == 42


def test_run_sweep_reuses_a_store_the_caller_already_resolved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a hook that already resolved its store is not charged for it a second time."""

    def _resolved_twice(**_: object) -> Store:
        message = "resolved twice"
        raise AssertionError(message)

    # Given a store the caller resolved for its own log line, a reachable vault so
    # the sweep proceeds past the no-vault check into gating, and Store.for_cwd
    # wired to fail if called again
    root = tmp_path / "vault-root"
    (root / "_system").mkdir(parents=True)
    (root / "_system" / "vault.toml").write_text("", encoding="utf-8")
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    monkeypatch.setattr(sweep_mod.Store, "for_cwd", staticmethod(_resolved_twice))
    # When the sweep runs with that store passed straight through
    sweep_mod.run_sweep(
        {"cwd": str(tmp_path), "transcript_path": ""},
        env={"XDG_STATE_HOME": str(tmp_path / "state"), sweep_mod.ROOT_ENV: str(root)},
        store=store,
    )
    # Then it gates on the given store without ever resolving one itself
    assert "sweep skipped: no transcript" in hooks_log_text(hooks_log)


def test_run_sweep_reuses_a_config_the_caller_already_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a hook that already loaded its config is not charged for loading it again."""

    def _loaded_twice(**_: object) -> SessionMemoryConfig:
        message = "loaded twice"
        raise AssertionError(message)

    # Given a config the caller already loaded, and SessionMemoryConfig.load wired
    # to fail if called again
    monkeypatch.setattr(sweep_mod.SessionMemoryConfig, "load", staticmethod(_loaded_twice))
    hooks_log = capture_hooks_log(tmp_path)
    store = store_at(tmp_path)
    # When the sweep runs with that config passed straight through
    sweep_mod.run_sweep(
        {"cwd": str(tmp_path), "transcript_path": ""},
        env={"XDG_STATE_HOME": str(tmp_path / "state")},
        store=store,
        config=SessionMemoryConfig(),
    )
    # Then it proceeds on the given config without ever loading one itself
    assert "sweep skipped: no vault" in hooks_log_text(hooks_log)


def test_run_sweep_chooses_no_cli_before_the_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the hook leaves the version handshake to the detached worker."""

    def _handshake(*_: object, **__: object) -> None:
        message = "handshake ran inside the hook"
        raise AssertionError(message)

    # Given a reachable vault and a handshake wired to fail if the hook runs it
    root = tmp_path / "vault-root"
    (root / "_system").mkdir(parents=True)
    (root / "_system" / "vault.toml").write_text("", encoding="utf-8")
    monkeypatch.setattr(sweep_mod.VaultCLI, "for_root", classmethod(_handshake))
    hooks_log = capture_hooks_log(tmp_path)
    # When the sweep gates a session with no transcript
    sweep_mod.run_sweep(
        {"cwd": str(tmp_path), "transcript_path": ""},
        env={"XDG_STATE_HOME": str(tmp_path / "state"), sweep_mod.ROOT_ENV: str(root)},
        store=store_at(tmp_path),
        config=SessionMemoryConfig(),
    )
    # Then it reaches the gate without ever choosing a CLI
    assert "sweep skipped: no transcript" in hooks_log_text(hooks_log)


def test_run_job_chooses_the_cli_for_the_located_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the worker resolves its CLI from the root the hook located."""
    store = _job_store(tmp_path)
    root = tmp_path / "vault"
    chosen: list[Path] = []

    def _for_root(cls: type, found: Path, *, env: object, version_timeout: int) -> _FakeVault:
        chosen.append(found)
        return _FakeVault(_target_at(root), root=found)

    monkeypatch.setattr(sweep_mod.VaultCLI, "for_root", classmethod(_for_root))
    runner = _RecordingRunner()
    sweep = Sweep(store, SessionMemoryConfig(), runner, vault_root=root)

    sweep._run_job(SweepJob(window=[_user("hi")], cwd=str(tmp_path), session_id="s"))

    assert chosen == [root]
    assert runner.prompt


def test_run_job_chooses_the_cli_with_the_worker_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the worker gives its version handshake the worker timeout."""
    store = _job_store(tmp_path)
    root = tmp_path / "vault"
    seen: list[int] = []

    def _for_root(cls: type, found: Path, *, env: object, version_timeout: int) -> _FakeVault:
        seen.append(version_timeout)
        return _FakeVault(_target_at(root), root=found)

    monkeypatch.setattr(sweep_mod.VaultCLI, "for_root", classmethod(_for_root))
    sweep = Sweep(store, SessionMemoryConfig(), _RecordingRunner(), vault_root=root)

    sweep._run_job(SweepJob(window=[_user("hi")], cwd=str(tmp_path), session_id="s"))

    assert seen == [WORKER_CLI_TIMEOUT]


def test_run_job_logs_the_skip_reason(tmp_path: Path) -> None:
    """Verify a lookup failure is logged with its reason rather than a generic skip."""

    class _TimedOutVault(_FakeVault):
        def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
            return Lookup(None, "project timed out after 120s")

    hooks_log = capture_hooks_log(tmp_path)
    sweep = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(),
        _FakeRunner([]),
        _TimedOutVault(_target_at(tmp_path / "vault")),
    )
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-timeout"))
    assert "sweep skipped: project timed out after 120s" in hooks_log_text(hooks_log)


def test_run_sweep_skips_before_gating_when_there_is_no_vault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a vault-less session logs the skip and never gates or spawns a worker."""
    spawned: list[object] = []
    monkeypatch.setattr(sweep_mod.Sweep, "_spawn_detached", lambda self, job: spawned.append(job))
    hooks_log = capture_hooks_log(tmp_path)

    # When the sweep runs with nothing naming a vault
    started = sweep_mod.run_sweep(
        {"cwd": str(tmp_path), "transcript_path": "x.jsonl"},
        env={"XDG_STATE_HOME": str(tmp_path / "state")},
    )

    # Then it logs why and never reaches the gate or the worker
    assert "sweep skipped: no vault" in hooks_log_text(hooks_log)
    assert started is False
    assert spawned == []


# ---------------------------------------------------------------------------
# Sweep log body inputs: the composed command, the commit list, the carry-forward log
# ---------------------------------------------------------------------------


def test_the_log_command_carries_no_body(sweep_factory, tmp_path):
    """Verify the composed log command never includes --body, which only the model can write."""
    sweep = sweep_factory()
    job = _job(cwd=str(tmp_path), session_id="abc")

    command = sweep._log_command(job)

    assert "--body" not in command
    assert "--session-id abc" in command
    assert " write-log " in command


@pytest.fixture
def utc_clock(monkeypatch: pytest.MonkeyPatch):
    """Pin local time to UTC so a rendered clock time is the same on every machine."""
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _title_handed_to_model(tmp_path: Path, job: SweepJob) -> str:
    """Run `job` and return the log title the model's environment received."""
    runner = _RecordingRunner()
    sweep = Sweep(
        _job_store(tmp_path), SessionMemoryConfig(), runner, _FakeVault(_target_at(tmp_path / "v"))
    )
    sweep._run_job(job)
    assert runner.extra_env is not None
    return runner.extra_env[LOG_TITLE_ENV]


@pytest.mark.usefixtures("utc_clock")
def test_run_job_hands_the_title_to_the_model_env(tmp_path):
    """Verify the title reaches the model through its environment, as the session's start."""
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="abc", started="2026-09-03T17:53:10Z")

    assert _title_handed_to_model(tmp_path, job) == "2026-09-03 17:53"


@pytest.mark.usefixtures("utc_clock")
def test_the_log_title_renders_the_start_in_local_time(tmp_path):
    """Verify a start recorded with an offset is shown on the local clock, not the recorded one."""
    job = SweepJob(
        window=[], cwd=str(tmp_path), session_id="abc", started="2026-09-03T23:30:00-04:00"
    )

    assert _title_handed_to_model(tmp_path, job) == "2026-09-04 03:30"


@pytest.mark.parametrize("started", ["", "not a time"])
def test_the_log_title_falls_back_to_now_without_a_usable_start(tmp_path, started):
    """Verify a session with no readable start is still titled with a date and a time."""
    job = SweepJob(window=[], cwd=str(tmp_path), session_id="abc", started=started)

    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", _title_handed_to_model(tmp_path, job))


def test_run_job_log_command_carries_no_title(tmp_path):
    """Verify the prompt's log command omits --title, which the environment supplies."""
    runner = _RecordingRunner()
    sweep = Sweep(
        _job_store(tmp_path), SessionMemoryConfig(), runner, _FakeVault(_target_at(tmp_path / "v"))
    )

    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="abc"))

    assert runner.prompt is not None
    command_lines = [
        line for line in runner.prompt.splitlines() if " write-log --session-id abc" in line
    ]
    assert len(command_lines) == 1
    assert "--title" not in command_lines[0]


def test_changes_are_empty_without_a_base_commit(sweep_factory, tmp_path):
    """Verify _changes reads as empty when no base commit was recorded for the session."""
    sweep = sweep_factory()

    assert sweep._changes(_job(cwd=str(tmp_path), session_id="abc")) == ""


def test_the_existing_log_is_found_by_session_id(sweep_factory, tmp_path):
    """Verify _existing_log matches a log note by its literal session_id frontmatter line."""
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "2026-01-01-demo.md").write_text(
        "---\nid: x\nsession_id: abc\n---\n\n## Summary\n\nearlier work\n", encoding="utf-8"
    )
    target = _target_at(tmp_path, logs=logs)

    assert "earlier work" in sweep_factory()._existing_log(target, "abc")


def test_existing_log_strips_the_frontmatter_block(sweep_factory, tmp_path):
    """Verify _existing_log returns only the body, with no frontmatter the model could carry into --body."""
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "2026-01-01-demo.md").write_text(
        "---\nid: x\nsession_id: abc\n---\n\n## Summary\n\nearlier work\n", encoding="utf-8"
    )
    target = _target_at(tmp_path, logs=logs)

    body = sweep_factory()._existing_log(target, "abc")

    assert "---" not in body
    assert "session_id" not in body
    assert "## Summary" in body


def test_no_existing_log_reads_as_empty(sweep_factory, tmp_path):
    """Verify _existing_log reads as empty when no log carries the session's id."""
    (tmp_path / "logs").mkdir()

    assert sweep_factory()._existing_log(_target_at(tmp_path), "abc") == ""


class _CwdCheckingRunner:
    """Records whether the working directory existed when the sweep handed it over."""

    def __init__(self) -> None:
        self.cwd_existed: bool | None = None

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        self.cwd_existed = Path(cwd).is_dir()
        return RunResult(success=True, exit_code=0, changed_files=[], text="done", stderr="")


def test_run_job_creates_the_project_folder_before_running(tmp_path: Path) -> None:
    """Verify a freshly registered project, with no folder yet, is swept in its first session."""
    # Given a target whose project folder does not exist on disk
    store = _job_store(tmp_path)
    project = tmp_path / "vault" / "projects" / "proj"
    target = Target(
        project_dir=project,
        learnings_dir=project / "learnings",
        backlog_path=project / "backlog.md",
        logs_dir=project / "logs",
    )
    runner = _CwdCheckingRunner()
    sweep = Sweep(store, SessionMemoryConfig(), runner, _FakeVault(target))
    job = SweepJob(window=[_user("remember this")], cwd=str(tmp_path), session_id="s1")

    # When running the job
    sweep._run_job(job)

    # Then the folder existed by the time the model was run inside it
    assert runner.cwd_existed is True
    assert project.is_dir()


_GOOD_LEARNING = '---\ntitle: "T"\nuuid: u\nsummary: "S"\ncreated: "2026-10-04"\nupdated: "2026-10-04"\n---\n\nBody\n'


def test_run_job_quarantines_a_malformed_new_learning(tmp_path: Path) -> None:
    """Verify a new learning without the page shape is set aside and noted."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    bad = target.learnings_dir / "bad-page.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: bad.write_text("---\nname: x\n---\nBody\n", encoding="utf-8")),
        _FakeVault(target),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-bad"))

    assert not bad.exists()
    assert f"malformed-quarantined: {bad.resolve()} (unexpected keys: name)" in notes
    assert len(list((store.state_dir / "quarantine").glob("*-bad-page.md"))) == 1


def test_run_job_keeps_a_conformant_new_learning(tmp_path: Path) -> None:
    """Verify a page with the right shape is left in place."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    good = target.learnings_dir / "good-page.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: good.write_text(_GOOD_LEARNING, encoding="utf-8")),
        _FakeVault(target),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-good"))

    assert good.exists()
    assert not any(n.startswith("malformed") for n in notes)


def test_run_job_restores_a_learning_rewritten_into_auto_memory_shape(tmp_path: Path) -> None:
    """Verify a committed learning rewritten with the wrong frontmatter returns to HEAD."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    page = target.learnings_dir / "good-page.md"
    page.write_text(_GOOD_LEARNING, encoding="utf-8")
    git_env = clean_environ()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@e.com"],
        ["config", "user.name", "T"],
        ["add", "-A"],
        ["commit", "-qm", "seed"],
    ):
        subprocess.run(["git", *args], cwd=vault_root, check=True, capture_output=True, env=git_env)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(
            lambda: page.write_text("---\nname: x\nmetadata:\n  a: b\n---\nNew\n", encoding="utf-8")
        ),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-auto"))

    assert page.read_text(encoding="utf-8") == _GOOD_LEARNING
    assert f"malformed-restored: {page.resolve()} (unexpected keys: name, metadata)" in notes


def test_modified_local_md_is_restored(tmp_path: Path) -> None:
    """Verify an edit to the person's CLAUDE.local.md returns to HEAD."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    local_md = _local_file(target, "CLAUDE.local.md")
    local_md.write_text("private notes\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: local_md.write_text("rewritten\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-local"))

    assert local_md.read_text(encoding="utf-8") == "private notes\n"
    message = _LOCAL_PROBLEM
    saved = list((store.state_dir / "quarantine").glob("*-CLAUDE.local.md"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == "rewritten\n"
    expected = (
        f"malformed-restored: {local_md.resolve()} ({message}; displaced copy saved to {saved[0]})"
    )
    assert expected in notes


def test_uncommitted_local_md_edit_survives_a_run_that_changes_it(tmp_path: Path) -> None:
    """Verify the restore returns the pre-run bytes, not HEAD, when the person's edit is uncommitted."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    local_md = _local_file(target, "CLAUDE.local.md")
    local_md.write_text("committed\n", encoding="utf-8")
    _seed_git(vault_root)
    local_md.write_text("uncommitted edit\n", encoding="utf-8")
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: local_md.write_text("rewritten\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-new-local"))

    assert local_md.read_text(encoding="utf-8") == "uncommitted edit\n"
    saved = list((store.state_dir / "quarantine").glob("*-CLAUDE.local.md"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == "rewritten\n"
    assert any(n.startswith("malformed-restored: ") and str(saved[0]) in n for n in notes)


def test_local_md_deleted_during_a_run_returns_with_its_pre_run_bytes(tmp_path: Path) -> None:
    """Verify a deleted CLAUDE.local.md comes back with uncommitted pre-run content."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    local_md = _local_file(target, "CLAUDE.local.md")
    local_md.write_text("committed\n", encoding="utf-8")
    _seed_git(vault_root)
    local_md.write_text("uncommitted edit\n", encoding="utf-8")
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(local_md.unlink),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-del-pre"))

    assert local_md.read_text(encoding="utf-8") == "uncommitted edit\n"
    assert any(n.startswith("deleted-restored: ") for n in notes)


def test_deleted_local_md_is_restored(tmp_path: Path) -> None:
    """Verify a CLAUDE.local.md the run deletes comes back from HEAD."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    local_md = _local_file(target, "CLAUDE.local.md")
    local_md.write_text("private notes\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(local_md.unlink),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-del-local"))

    assert local_md.read_text(encoding="utf-8") == "private notes\n"
    message = _LOCAL_PROBLEM
    assert any(n.startswith("deleted-restored: ") and message in n for n in notes)


_LOCAL_PROBLEM = "local/ is the person's, not the sweep's"


def _local_file(target: Target, relative: str) -> Path:
    """A path under the project's local/ folder, its parent created."""
    path = target.project_dir / "local" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_modified_local_skill_file_is_restored_with_its_copy_saved(tmp_path: Path) -> None:
    """Verify an edit to a skill file under local/ returns to its pre-run bytes."""
    # Given a committed skill file under local/
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    skill = _local_file(target, "claude/skills/a/SKILL.md")
    skill.write_text("the skill\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: skill.write_text("rewritten\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    # When a sweep rewrites it
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-skill"))

    # Then the person's bytes are back and the displaced copy is in quarantine
    assert skill.read_text(encoding="utf-8") == "the skill\n"
    saved = list((store.state_dir / "quarantine").glob("*-SKILL.md"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == "rewritten\n"
    expected = (
        f"malformed-restored: {skill.resolve()} "
        f"({_LOCAL_PROBLEM}; displaced copy saved to {saved[0]})"
    )
    assert expected in notes


def test_new_local_file_not_in_head_is_left_in_place(tmp_path: Path) -> None:
    """Verify a file that appears under local/ during a run and HEAD lacks stays with a note."""
    # Given a committed vault with no rule under local/
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    _local_file(target, "CLAUDE.local.md").write_text("notes\n", encoding="utf-8")
    _seed_git(vault_root)
    rule = _local_file(target, "claude/rules/b.md")
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: rule.write_text("a new rule\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    # When a rule appears there during the run
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-new-rule"))

    # Then it is left in place, nothing is quarantined, and the note says so
    assert rule.read_text(encoding="utf-8") == "a new rule\n"
    assert not list((store.state_dir / "quarantine").glob("*-b.md"))
    expected = f"local-kept: {rule.resolve()} ({_LOCAL_PROBLEM}; not in HEAD, left in place)"
    assert expected in notes


def test_deleted_local_skill_file_returns_from_the_capture(tmp_path: Path) -> None:
    """Verify a skill file deleted during a run comes back with its uncommitted pre-run bytes."""
    # Given a skill file whose latest edit is not committed
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    script = _local_file(target, "claude/skills/a/scripts/run.sh")
    script.write_text("committed\n", encoding="utf-8")
    _seed_git(vault_root)
    script.write_text("uncommitted\n", encoding="utf-8")
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(script.unlink),
        _FakeVault(target, root=vault_root),
    )

    # When the run deletes it
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-del-skill"))

    # Then the pre-run bytes are back
    assert script.read_text(encoding="utf-8") == "uncommitted\n"
    assert f"deleted-restored: {script.resolve()} ({_LOCAL_PROBLEM})" in notes


_TOKEN = "token = 'ghp_" + "a" * 36 + "'\n"


def test_new_local_file_holding_a_secret_keeps_its_exact_bytes(tmp_path: Path) -> None:
    """Verify a file that appears under local/ is never redacted by the secret scrub."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    _local_file(target, "CLAUDE.local.md").write_text("notes\n", encoding="utf-8")
    _seed_git(vault_root)
    rule = _local_file(target, "claude/rules/b.md")
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: rule.write_text(_TOKEN, encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-secret-new"))

    assert rule.read_text(encoding="utf-8") == _TOKEN
    assert not any(n.startswith("secret-") for n in notes)


def test_modified_local_file_holding_a_secret_saves_the_unredacted_copy(tmp_path: Path) -> None:
    """Verify a modified local/ file is restored and its saved copy keeps the secret verbatim."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    local_md = _local_file(target, "CLAUDE.local.md")
    local_md.write_text("notes\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: local_md.write_text(_TOKEN, encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-secret-mod"))

    assert local_md.read_text(encoding="utf-8") == "notes\n"
    saved = list((store.state_dir / "quarantine").glob("*-CLAUDE.local.md"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == _TOKEN
    assert not any(n.startswith("secret-") for n in notes)


def test_deleted_skill_folder_returns_whole(tmp_path: Path) -> None:
    """Verify a skill folder the run removes comes back file by file, folders included."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    skill = target.project_dir / "local" / "claude" / "skills" / "a"
    _local_file(target, "claude/skills/a/SKILL.md").write_text("skill\n", encoding="utf-8")
    _local_file(target, "claude/skills/a/scripts/run.sh").write_text("run\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: shutil.rmtree(skill)),
        _FakeVault(target, root=vault_root),
    )

    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-rm-skill"))

    assert (skill / "SKILL.md").read_text(encoding="utf-8") == "skill\n"
    assert (skill / "scripts" / "run.sh").read_text(encoding="utf-8") == "run\n"


def test_debris_under_local_is_neither_captured_nor_restored(tmp_path: Path) -> None:
    """Verify debris under local/ is left as the run left it."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    debris = _local_file(target, "claude/skills/a/.DS_Store")
    debris.write_text("before\n", encoding="utf-8")
    cache = _local_file(target, "claude/skills/a/__pycache__/m.pyc")
    cache.write_text("before\n", encoding="utf-8")
    _seed_git(vault_root)

    def _write() -> None:
        debris.write_text("after\n", encoding="utf-8")
        cache.unlink()

    guard = WriteGuard(state_dir=store.state_dir, vault_root=vault_root)
    guard.capture_local(target)
    sweep = Sweep(
        store, SessionMemoryConfig(), _WritingRunner(_write), _FakeVault(target, root=vault_root)
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-debris"))

    assert guard.local_before == {}
    assert debris.read_text(encoding="utf-8") == "after\n"
    assert not cache.exists()
    guard_notes = ("deleted-", "malformed-", "local-kept")
    assert not any(n.startswith(guard_notes) for n in notes)


def test_new_local_file_head_holds_is_restored_with_its_copy_saved(tmp_path: Path) -> None:
    """Verify a file the run recreates under local/ returns to HEAD with the run's copy saved."""
    # Given a committed rule the person has since deleted
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    rule = _local_file(target, "claude/rules/b.md")
    rule.write_text("committed\n", encoding="utf-8")
    _seed_git(vault_root)
    rule.unlink()
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: rule.write_text("recreated\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    # When the run writes it again
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-recreate"))

    # Then HEAD's content is back and the run's copy is in quarantine
    assert rule.read_text(encoding="utf-8") == "committed\n"
    saved = list((store.state_dir / "quarantine").glob("*-b.md"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == "recreated\n"
    assert any(n.startswith(f"malformed-restored: {rule.resolve()}") for n in notes)


def test_modified_legacy_local_md_is_still_restored(tmp_path: Path) -> None:
    """Verify a CLAUDE.local.md not yet moved into local/ is still the person's."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    legacy = target.project_dir / "CLAUDE.local.md"
    legacy.write_text("private notes\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: legacy.write_text("rewritten\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-legacy"))

    assert legacy.read_text(encoding="utf-8") == "private notes\n"
    assert any(n.startswith(f"malformed-restored: {legacy.resolve()}") for n in notes)


def _seed_git(root: Path) -> None:
    """Commit everything under `root` into a fresh repository, ignored files included."""
    git_env = clean_environ()
    for args in (
        ["init", "-q"],
        ["config", "user.email", "t@e.com"],
        ["config", "user.name", "T"],
        ["add", "-A", "-f"],
        ["commit", "-qm", "seed"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, env=git_env)


def _write_unreadable(path: Path, text: str) -> None:
    """Write `text` to `path`, then take away every permission so no read succeeds."""
    path.write_text(text, encoding="utf-8")
    path.chmod(0)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_run_job_quarantines_an_unreadable_new_learning(tmp_path: Path) -> None:
    """Verify a learning the run created that cannot be read is set aside, not left to block git."""
    # Given a run that writes a learning nobody can read
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    page = target.learnings_dir / "locked-page.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: _write_unreadable(page, _GOOD_LEARNING)),
        _FakeVault(target),
    )

    # When running the job
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-locked"))

    # Then the page is quarantined and noted as unreadable
    assert not page.exists()
    assert f"unreadable-quarantined: {page.resolve()}" in notes
    assert len(list((store.state_dir / "quarantine").glob("*-locked-page.md"))) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_run_job_quarantines_an_unreadable_modified_learning(tmp_path: Path) -> None:
    """Verify a committed learning the run left unreadable is quarantined rather than restored."""
    # Given a committed learning that the run rewrites and leaves unreadable
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    page = target.learnings_dir / "good-page.md"
    page.write_text(_GOOD_LEARNING, encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: _write_unreadable(page, _GOOD_LEARNING + "More\n")),
        _FakeVault(target, root=vault_root),
    )

    # When running the job
    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-locked"))

    # Then the unknown content is moved aside, not overwritten from HEAD
    assert not page.exists()
    assert f"unreadable-quarantined: {page.resolve()}" in notes
    assert not any(n.startswith("malformed-restored") for n in notes)
    assert len(list((store.state_dir / "quarantine").glob("*-good-page.md"))) == 1


def test_enforce_shapes_quarantines_a_learning_the_snapshot_could_not_read(
    tmp_path: Path,
) -> None:
    """Verify a learning the after-snapshot recorded as unreadable is quarantined."""
    # Given a learning the snapshot could not read, though it reads now
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    page = target.learnings_dir / "flaky-page.md"
    page.write_text(_GOOD_LEARNING, encoding="utf-8")
    resolved = page.resolve()
    sweep = Sweep(store, SessionMemoryConfig(), _RecordingRunner(), _FakeVault(target))

    # When enforcing shapes
    notes = _guard(sweep).enforce_shapes(
        Changes(created=(resolved,), unreadable=(resolved,)), target
    )

    # Then it is quarantined as unreadable
    assert notes == [f"unreadable-quarantined: {resolved}"]
    assert not page.exists()


def test_run_job_quarantines_a_stray_top_level_file(tmp_path: Path) -> None:
    """Verify a file written directly in the project folder is set aside."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    stray = target.project_dir / "MEMORY.md"
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: stray.write_text("index", encoding="utf-8")),
        _FakeVault(target),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-stray"))

    assert not stray.exists()
    assert f"malformed-quarantined: {stray.resolve()} (stray top-level file)" in notes


@pytest.mark.parametrize(
    "relative",
    [
        "learnings/.DS_Store",
        "logs/2026-10-13-09-41.md~",
        "Thumbs.db",
        "learnings/page.sync-conflict-20260101-120000-ABCDEFG.md",
    ],
)
def test_run_job_leaves_debris_alone(tmp_path: Path, relative: str) -> None:
    """Verify sync, editor, and OS debris is never quarantined as a malformed page."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    debris = target.project_dir / relative
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: debris.write_text("x", encoding="utf-8")),
        _FakeVault(target),
    )

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-debris"))

    assert debris.exists()
    assert not any(n.startswith("malformed") for n in notes)


@pytest.mark.parametrize("field_name", ["learnings", "logs"])
def test_run_job_quarantines_a_page_nested_in_a_field(tmp_path: Path, field_name: str) -> None:
    """Verify a new file in a field's sub-directory is set aside, since no reader sees it."""
    store = _job_store(tmp_path)
    target = _target_at(tmp_path / "vault")
    nested = target.project_dir / field_name / "sub" / "page.md"

    def _write() -> None:
        nested.parent.mkdir()
        nested.write_text(_GOOD_LEARNING, encoding="utf-8")

    sweep = Sweep(store, SessionMemoryConfig(), _WritingRunner(_write), _FakeVault(target))

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-nest"))

    assert not nested.exists()
    assert f"malformed-quarantined: {nested.resolve()} (nested in a field)" in notes


def test_local_md_restore_that_raises_names_the_saved_copy(tmp_path: Path, monkeypatch) -> None:
    """Verify a restore that fails to run keeps the file and names the copy saved aside."""
    vault_root = tmp_path / "vault"
    store = _job_store(tmp_path)
    target = _target_at(vault_root)
    local_md = _local_file(target, "CLAUDE.local.md")
    local_md.write_text("private notes\n", encoding="utf-8")
    _seed_git(vault_root)
    sweep = Sweep(
        store,
        SessionMemoryConfig(),
        _WritingRunner(lambda: local_md.write_text("edited\n", encoding="utf-8")),
        _FakeVault(target, root=vault_root),
    )

    def failing_write(_path: Path, _data: bytes) -> None:
        msg = "disk full"
        raise OSError(msg)

    monkeypatch.setattr(guard_mod, "write_atomic", failing_write)

    notes = sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id="sess-hung"))

    saved = list((store.state_dir / "quarantine").glob("*-CLAUDE.local.md"))
    assert len(saved) == 1
    assert saved[0].read_text(encoding="utf-8") == "edited\n"
    assert local_md.read_text(encoding="utf-8") == "edited\n"
    note = next(n for n in notes if n.startswith("malformed-unremovable: "))
    assert str(saved[0]) in note


class _CommittingVault(_FakeVault):
    """A fake vault whose commit is the real one, for cases that need real git history."""

    def commit(self, *, env: dict, note: str = "") -> CommitOutcome:
        self.notes.append(note)
        return commit_vault(self.root, env=env, timeout=5, note=note)


@pytest.mark.parametrize("sync_on", [True, False], ids=["sync-on", "sync-off"])
def test_sweep_worker_pushes_its_commit_only_when_sync_is_on(
    tmp_path: Path, *, sync_on: bool
) -> None:
    """Verify a finished sweep sends its pages to the vault's remote when sync is on."""
    # Given a vault cloned from a remote, holding a page the sweep wrote
    remote, (root,) = remote_with_clones(tmp_path / "git", "vault")
    target = _target_at(root)
    (target.learnings_dir / "new.md").write_text("# New\n", encoding="utf-8")
    env = {**clean_environ(), "XDG_STATE_HOME": str(tmp_path / "xdg")}
    store = Store(key="k", state_dir=_project_lock(env, "self").parent)
    sweep = Sweep(
        store,
        SessionMemoryConfig(vault_sync=sync_on),
        _FakeRunner([]),
        _CommittingVault(target, root=root),
        env=env,
    )

    # When the worker runs
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))

    # Then the remote holds the sweep's commit only when sync is on
    pushed = git("rev-parse", "HEAD", cwd=remote) == git("rev-parse", "HEAD", cwd=root)
    assert pushed is sync_on


class _UnregisteredCommittingVault(_CommittingVault):
    """A real git vault whose project lookup fails, so the worker skips before its own commit."""

    def project_lookup(self, *, cwd: Path, env: dict, timeout: int) -> Lookup:
        return Lookup(None, reason="project not registered")


def test_a_worker_that_skips_its_sweep_still_pushes_the_session_commit(tmp_path: Path) -> None:
    """Verify the session's commit still leaves the machine when the spawned worker stops early.

    SessionEnd starts no sync of its own once a worker is spawned, so the worker owes one.
    """
    # Given a vault cloned from a remote, already holding the session's unpushed commit
    remote, (root,) = remote_with_clones(tmp_path / "git", "vault")
    git("commit", "-q", "--allow-empty", "-m", "session end commit", cwd=root)
    env = {**clean_environ(), "XDG_STATE_HOME": str(tmp_path / "xdg")}
    store = Store(key="k", state_dir=_project_lock(env, "self").parent)
    sweep = Sweep(
        store,
        SessionMemoryConfig(vault_sync=True),
        _FakeRunner([]),
        _UnregisteredCommittingVault(_target_at(root), root=root),
        env=env,
    )

    # When the worker runs and finds its project unregistered
    sweep._run_job(SweepJob(window=[], cwd=str(tmp_path), session_id=""))

    # Then the remote still holds the session's commit
    assert git("rev-parse", "HEAD", cwd=remote) == git("rev-parse", "HEAD", cwd=root)
