"""Tests for detaching work from a hook (double-fork daemonization, os.fork/_exit mocked)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from sessionhooks import daemon  # ty: ignore[unresolved-import]

from tests.plugin.conftest import capture_hooks_log, hooks_log_text

if TYPE_CHECKING:
    from pathlib import Path


class _ExitCalled(Exception):  # noqa: N818
    """Stands in for os._exit, which never returns, so a mock must not either."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _mock_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    def _exit(code: int) -> None:
        raise _ExitCalled(code)

    monkeypatch.setattr(os, "_exit", _exit)


def test_detach_skips_when_the_first_fork_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify a fork failure skips the work rather than blocking the hook."""
    # Given os.fork forced to always fail
    state = capture_hooks_log(tmp_path)

    def _raise() -> None:
        message = "cannot fork"
        raise OSError(message)

    monkeypatch.setattr(os, "fork", _raise)

    # When detaching work
    started = daemon.detach(lambda: None, out_path=tmp_path / "w.out", name="sweep")

    # Then nothing started and the log says why
    assert started is False
    assert "sweep skipped: fork failed" in hooks_log_text(state)


def test_detach_parent_reaps_the_intermediate_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the calling process (the hook) reaps its child and returns without blocking."""
    # Given os.fork reporting a positive pid, as the parent branch sees it
    waited: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "fork", lambda: 4242)
    monkeypatch.setattr(os, "waitpid", lambda pid, opts: waited.append((pid, opts)) or (pid, 0))

    # When detaching work
    started = daemon.detach(lambda: None, out_path=tmp_path / "w.out", name="sweep")

    # Then the parent reaps the intermediate child and reports a start
    assert started is True
    assert waited == [(4242, 0)]


@pytest.mark.parametrize("second_fork", ["fails", "succeeds"])
def test_detach_intermediate_child_exits_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, second_fork: str
) -> None:
    """Verify the intermediate child exits whether or not it could fork the daemon."""
    # Given the first fork landing in the intermediate child
    calls = {"n": 0}

    def _fork() -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            return 0
        if second_fork == "fails":
            message = "cannot fork"
            raise OSError(message)
        return 999

    monkeypatch.setattr(os, "fork", _fork)
    monkeypatch.setattr(os, "setsid", lambda: None)
    _mock_exit(monkeypatch)
    ran: list[str] = []

    # When detaching work
    with pytest.raises(_ExitCalled) as excinfo:
        daemon.detach(lambda: ran.append("run"), out_path=tmp_path / "w.out", name="sweep")

    # Then the intermediate child exits cleanly without running the work itself
    assert excinfo.value.code == 0
    assert ran == []


def test_detach_grandchild_redirects_output_runs_the_work_then_exits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the daemon sends its stdio to the output file, runs the work, then exits."""
    # Given both forks landing in the child branch, so this call is the daemon itself
    monkeypatch.setattr(os, "fork", lambda: 0)
    monkeypatch.setattr(os, "setsid", lambda: None)
    dup2_targets: list[int] = []
    monkeypatch.setattr(os, "dup2", lambda _src, dst: dup2_targets.append(dst))
    _mock_exit(monkeypatch)
    ran: list[str] = []
    out = tmp_path / "state" / "w.out"

    # When detaching work
    with pytest.raises(_ExitCalled) as excinfo:
        daemon.detach(lambda: ran.append("run"), out_path=out, name="sweep")

    # Then stdin, stdout, and stderr are redirected, the work runs, and the daemon exits
    assert sorted(dup2_targets) == [0, 1, 2]
    assert out.exists()
    assert ran == ["run"]
    assert excinfo.value.code == 0


def test_detach_grandchild_logs_a_crash_in_the_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify work that raises is logged with its traceback, never escaping the daemon."""
    # Given the daemon branch and work that raises
    state = capture_hooks_log(tmp_path)
    monkeypatch.setattr(os, "fork", lambda: 0)
    monkeypatch.setattr(os, "setsid", lambda: None)
    monkeypatch.setattr(os, "dup2", lambda _src, _dst: None)
    _mock_exit(monkeypatch)

    def _boom() -> None:
        message = "boom"
        raise RuntimeError(message)

    # When detaching it
    with pytest.raises(_ExitCalled):
        daemon.detach(_boom, out_path=tmp_path / "w.out", name="sync")

    # Then the crash is on record
    assert "sync worker crashed" in hooks_log_text(state)


def test_detach_runs_the_work_even_when_its_output_file_cannot_be_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify an unusable output path leaves stdio alone and still runs the work."""
    # Given the daemon branch and a plain file where the output folder should be
    monkeypatch.setattr(os, "fork", lambda: 0)
    monkeypatch.setattr(os, "setsid", lambda: None)
    dup_calls: list[int] = []
    monkeypatch.setattr(os, "dup2", lambda _src, dst: dup_calls.append(dst))
    _mock_exit(monkeypatch)
    blocker = tmp_path / "state"
    blocker.write_text("blocker", encoding="utf-8")
    ran: list[str] = []

    # When detaching work
    with pytest.raises(_ExitCalled):
        daemon.detach(lambda: ran.append("run"), out_path=blocker / "w.out", name="sweep")

    # Then stdio was never touched, and the work still ran
    assert dup_calls == []
    assert ran == ["run"]
