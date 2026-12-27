"""Verify a sweep that fails is announced once and tried again later."""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

import pytest
from sessionhooks import failed_sweeps as failed_mod  # ty: ignore[unresolved-import]
from sessionhooks.config import SessionMemoryConfig  # ty: ignore[unresolved-import]
from sessionhooks.failed_sweeps import FailedSweeps  # ty: ignore[unresolved-import]
from sessionhooks.locks import Lock  # ty: ignore[unresolved-import]
from sessionhooks.runner import RunResult  # ty: ignore[unresolved-import]
from sessionhooks.sweep import (  # ty: ignore[unresolved-import]
    RETRIES_PER_WORKER,
    SWEEP_ENABLED_ENV,
    Sweep,
    SweepJob,
)

from tests.plugin._store_factory import store_at
from tests.plugin._transcript_factory import user, write_transcript
from tests.plugin.test_sweep import _FakeVault, _meaningful, _target_at

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

SPEND_LIMIT = "API Error: 400 You have reached your specified workspace API usage limits."


@dataclass
class _KeyedRunner:
    """A runner whose API key is blocked or working, recording each prompt it was sent."""

    exit_code: int = 1
    billed: bool = False
    prompts: list[str] = field(default_factory=list)

    def run(
        self, prompt: str, *, cwd: str, extra_env: Mapping[str, str] | None = None
    ) -> RunResult:
        self.prompts.append(prompt)
        return RunResult(
            success=self.exit_code == 0,
            exit_code=self.exit_code,
            changed_files=[],
            text=SPEND_LIMIT if self.exit_code else "done",
            stderr="",
            billed=self.billed,
        )


@pytest.fixture(autouse=True)
def _no_wait_between_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a retry follow its failure at once, except where a test sets the gap itself."""
    monkeypatch.setattr(failed_mod, "RETRY_GAP_SECONDS", 0)


@pytest.fixture
def runner() -> _KeyedRunner:
    """A runner whose key is blocked until a test sets `exit_code` to 0."""
    return _KeyedRunner()


@pytest.fixture
def sweep(tmp_path: Path, runner: _KeyedRunner, monkeypatch: pytest.MonkeyPatch) -> Sweep:
    """A sweep over a reachable vault that runs its worker in this process."""
    built = Sweep(
        store_at(tmp_path),
        SessionMemoryConfig(min_exchanges=5),
        runner,
        _FakeVault(_target_at(tmp_path / "vault")),
        env={"XDG_STATE_HOME": str(tmp_path / "xdg")},
    )
    monkeypatch.setattr(built, "_spawn_detached", lambda job: built._run_worker(job) or True)
    return built


@pytest.fixture
def end_session(tmp_path: Path, sweep: Sweep):
    """End a session: a long one by default, or a short one the sweep has no use for."""

    def _end(session_id: str, *, long: bool = True, **event: str) -> bool:
        path = tmp_path / f"{session_id}.jsonl"
        opening = user(f"opening of {session_id}")
        write_transcript(path, [opening, *(_meaningful(20) if long else [])])
        return sweep.trigger(
            {
                "cwd": str(tmp_path),
                "transcript_path": str(path),
                "session_id": session_id,
                **event,
            }
        )

    return _end


@pytest.fixture
def waiting(tmp_path: Path):
    """The ids of the sessions whose sweep failed and has not been made up for."""
    return lambda: {failure.session_id for failure in FailedSweeps(tmp_path / "state").all()}


@pytest.mark.parametrize("long", [True, False])
def test_a_failed_sweep_runs_again_when_a_later_session_ends(
    end_session, runner: _KeyedRunner, waiting, long: bool
) -> None:
    """Verify a session lost to a blocked key is recorded once the key works again."""
    # Given a session whose sweep hit the spend limit
    end_session("lost")
    assert waiting() == {"lost"}

    # When the limit is lifted and any later session ends, long enough to sweep or not
    runner.exit_code = 0
    runner.prompts.clear()
    end_session("later", long=long)

    # Then the lost session was swept and nothing waits
    assert sum("opening of lost" in prompt for prompt in runner.prompts) == 1
    assert waiting() == set()


def test_a_blocked_key_costs_one_attempt_per_session_end(
    end_session, runner: _KeyedRunner, waiting
) -> None:
    """Verify waiting sweeps are not all tried against a key that just failed."""
    # Given two sessions lost to a blocked key
    end_session("one")
    end_session("two")
    runner.prompts.clear()

    # When a session worth sweeping ends, then a short one
    end_session("three")
    assert len(runner.prompts) == 1
    end_session("short", long=False)

    # Then each made one attempt and nothing was forgotten
    assert len(runner.prompts) == 2
    assert waiting() == {"one", "two", "three"}


def test_a_sweep_that_keeps_failing_does_not_hold_up_the_others(
    end_session, runner: _KeyedRunner
) -> None:
    """Verify a session that always fails moves behind the ones not yet tried."""
    # Given two waiting sessions
    end_session("one")
    end_session("two")
    runner.prompts.clear()

    # When two short sessions end while sweeps still fail
    end_session("short-1", long=False)
    end_session("short-2", long=False)

    # Then each waiting session had a turn
    assert "opening of one" in runner.prompts[0]
    assert "opening of two" in runner.prompts[1]


def test_one_worker_limits_how_many_it_retries(end_session, runner: _KeyedRunner, waiting) -> None:
    """Verify a long backlog cannot outlast the wait of a sweep queued behind it."""
    # Given more waiting sessions than one worker retries
    for number in range(RETRIES_PER_WORKER + 2):
        end_session(f"lost-{number}")
    runner.exit_code = 0

    # When one short session ends
    end_session("short", long=False)

    # Then the rest wait for the next one
    assert len(waiting()) == 2


def test_a_billed_failure_waits_without_a_retry(end_session, runner: _KeyedRunner, waiting) -> None:
    """Verify a run that used tokens and failed is not paid for again unasked."""
    # Given a sweep that failed after the model ran
    runner.billed = True
    end_session("slow")
    runner.prompts.clear()

    # When a later session ends
    end_session("short", long=False)

    # Then it was not run again, but is still on record
    assert runner.prompts == []
    assert waiting() == {"slow"}


def test_retries_of_one_session_are_spaced_out(
    end_session, runner: _KeyedRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a run of short sessions does not start a doomed retry at every one."""
    # Given a failure from moments ago
    end_session("lost")
    runner.prompts.clear()
    monkeypatch.setattr(failed_mod, "RETRY_GAP_SECONDS", 3600)

    # When a short session ends, then no worker starts
    assert end_session("short", long=False) is False
    assert runner.prompts == []


def test_a_retry_leaves_a_resumed_session_alone(
    end_session, tmp_path: Path, runner: _KeyedRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a failed session is not swept while a person works in it again."""
    # Given a failure old enough to retry whose transcript was written moments ago
    end_session("lost")
    runner.prompts.clear()
    monkeypatch.setattr(failed_mod, "RETRY_GAP_SECONDS", 3600)
    failures = FailedSweeps(tmp_path / "state")
    failures.record(replace(failures.all()[0], last_attempt=0.0))

    # When a short session ends, then nothing ran
    end_session("short", long=False)
    assert runner.prompts == []

    # When the transcript has been quiet for the gap, then the retry runs
    os.utime(tmp_path / "lost.jsonl", (0, 0))
    end_session("short", long=False)
    assert len(runner.prompts) == 1


def test_a_retry_that_never_reaches_the_model_counts_as_an_attempt(
    end_session, sweep: Sweep, runner: _KeyedRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a session whose prompt cannot be built does not hold up the others."""
    # Given two waiting sessions, the first of which cannot be prepared
    end_session("one")
    end_session("two")
    runner.prompts.clear()
    compose = sweep.compose
    monkeypatch.setattr(
        sweep,
        "compose",
        lambda job: "no project" if job.session_id == "one" else compose(job),
    )

    # When two short sessions end
    end_session("short-1", long=False)
    end_session("short-2", long=False)

    # Then the second waiting session had its turn
    assert len(runner.prompts) == 1
    assert "opening of two" in runner.prompts[0]


def test_a_session_swept_by_hand_is_not_swept_again(
    end_session, tmp_path: Path, runner: _KeyedRunner, waiting
) -> None:
    """Verify a failure is dropped when nothing in the session is left to sweep."""
    # Given a failed session whose transcript no longer holds anything unswept
    end_session("lost")
    write_transcript(tmp_path / "lost.jsonl", [])
    runner.prompts.clear()

    # When a later session ends
    end_session("short", long=False)

    # Then it was dropped without a run
    assert runner.prompts == []
    assert waiting() == set()


def test_a_session_with_sweeps_off_retries_nothing(
    end_session, sweep: Sweep, runner: _KeyedRunner
) -> None:
    """Verify a session started with sweeps off never starts one for another session."""
    # Given a waiting session
    end_session("lost")
    runner.prompts.clear()

    # When a session with sweeps turned off ends
    sweep.env = {**sweep.env, SWEEP_ENABLED_ENV: "false"}

    # Then no worker starts
    assert end_session("lane") is False
    assert runner.prompts == []


def test_a_retry_leaves_a_running_sweep_alone(end_session, sweep: Sweep, runner) -> None:
    """Verify two workers never sweep one waiting session at the same time."""
    # Given a waiting session and another worker holding the project's lock
    end_session("lost")
    runner.prompts.clear()
    held = Lock(sweep.store.lock_path)
    assert held.acquire()

    # When a short session ends
    try:
        end_session("short", long=False)
    finally:
        held.release()

    # Then nothing ran
    assert runner.prompts == []


def test_a_sweep_runs_where_the_checkout_still_exists(
    end_session, sweep: Sweep, runner: _KeyedRunner, tmp_path: Path
) -> None:
    """Verify a session from a deleted worktree is swept from the project's own checkout."""
    # Given a session whose folder was deleted before its sweep ran
    worktree = tmp_path / "gone"
    main = tmp_path / "main"
    main.mkdir()
    sweep.store = replace(sweep.store, root=main)

    # When the session ends
    end_session("lost", cwd=str(worktree))

    # Then the prompt points at the checkout that remains
    assert str(tmp_path / "main") in runner.prompts[0]
    assert str(worktree) not in runner.prompts[0]


def test_a_failure_is_forgotten_after_its_limit(
    end_session, waiting, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify failures nobody made up for do not wait forever."""
    # Given a failure
    end_session("lost")

    # When longer than the limit has passed
    monkeypatch.setattr(failed_mod, "KEEP_SECONDS", -1)

    # Then it is gone
    assert waiting() == set()


def test_the_notice_shows_each_failure_once(end_session, tmp_path: Path) -> None:
    """Verify the notice names the session and the reason, and does not repeat."""
    # Given a failed session
    end_session("lost")
    failures = FailedSweeps(tmp_path / "state")

    # When a session start shows the notice
    unannounced = failures.unannounced()
    notice = failed_mod.notice(unannounced, root=tmp_path)
    failures.mark_announced(unannounced)

    # Then it held what a person needs, and a second failure of the same session stays quiet
    assert "lost" in notice
    assert SPEND_LIMIT in notice
    end_session("lost")
    assert failures.unannounced() == []


def test_a_failure_that_loses_its_retry_is_shown_again(
    end_session, tmp_path: Path, runner: _KeyedRunner
) -> None:
    """Verify a person who was promised a retry learns that there will be none."""
    # Given a shown failure that was due a retry
    end_session("lost")
    failures = FailedSweeps(tmp_path / "state")
    failures.mark_announced(failures.unannounced())

    # When the retry uses tokens and fails
    runner.billed = True
    end_session("short", long=False)

    # Then the next session start says it is not tried again
    assert [failure.retry for failure in failures.unannounced()] == [False]


def test_a_failure_after_a_cleared_one_is_shown(end_session, tmp_path: Path) -> None:
    """Verify a marker written just after its record was cleared hides no later failure."""
    # Given a session start that marks a failure the worker has already cleared
    end_session("lost")
    failures = FailedSweeps(tmp_path / "state")
    unannounced = failures.unannounced()
    failures.clear("lost")
    failures.mark_announced(unannounced)

    # When the same session fails again, then it is shown
    end_session("lost")
    assert [failure.session_id for failure in failures.unannounced()] == ["lost"]


def test_a_session_id_cannot_name_a_file_elsewhere(sweep: Sweep, tmp_path: Path) -> None:
    """Verify a failure is never written outside its own folder."""
    # Given a job whose session id is a path
    job = SweepJob(
        window=[],
        cwd=str(tmp_path),
        session_id="../escaped",
        transcript_path=str(tmp_path / "t.jsonl"),
    )

    # When its sweep fails
    sweep._run_job(job)

    # Then nothing was written
    assert not list(tmp_path.rglob("escaped*"))
