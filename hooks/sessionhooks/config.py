"""Flat, file-based plugin configuration with a global->project cascade.

Resolution (low to high precedence): built-in defaults, then
~/.claude/sessionmemory.toml, then $CLAUDE_PROJECT_DIR/.claude/
sessionmemory.toml (project wins per key). The schema is five flat tables,
`[vault]`, `[inject]`, `[sweep]`, `[local]`, and `[log]`; there are no profiles or per-hook
disable lists. Any read or parse error is swallowed (warned to stderr) so a
broken config never wedges a session.

The global file can also hold `[projects] exclude`. The hooks never read it: the CLI owns
the match and reports it in `project --json`.

`[vault] root` is the fallback for locating the vault when
`$SESSIONMEMORY_VAULT` is unset. It exists because a hook does not inherit an
interactive shell's profile, so a root exported in `.zshrc` is invisible to a
session started from a GUI launcher.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

CONFIG_NAME = "sessionmemory.toml"

DEFAULT_SWEEP_MODEL = "claude-sonnet-5-6"
# Counts individual meaningful messages (user + assistant), not paired turns,
# so this is ~5 back-and-forth turns, a floor that keeps trivial sessions
# (a quick question, a one-line fix) from triggering a sweep at all.
DEFAULT_MIN_EXCHANGES = 10
# Measured on the human's messages only. Together these reject the sessions that
# leave nothing behind: a couple of maintenance commands, or an exit after a
# single instruction. Substance is deliberately not a proxy for committed work --
# a long question that changed no code is exactly what the sweep exists to keep.
DEFAULT_MIN_USER_MESSAGES = 3
DEFAULT_MIN_USER_CHARS = 200
# A sweep reads the repo and commits before it writes, so one still running at
# ten minutes is stuck rather than slow.
DEFAULT_SWEEP_TIMEOUT = 600
DEFAULT_LOG_LEVEL = "info"
# `off` is a level name rather than a separate toggle so one key answers both
# "how much" and "whether", and a misspelling falls back to info instead of silence.
LOG_LEVELS = frozenset({"debug", "info", "warning", "error", "off"})
# Settings about the one vault every project shares, which a project's file cannot change.
GLOBAL_ONLY_KEYS = frozenset({("vault", "sync")})


# Set to an off value by whatever starts a session that must not be swept, such as an
# agent opening one to do part of a plan. It leaves the other hooks running.
SWEEP_ENABLED_ENV = "SESSIONMEMORY_SWEEP_ENABLED"
SWEEP_OFF_VALUES = frozenset({"false", "0"})


@dataclass(frozen=True, slots=True)
class SessionMemoryConfig:
    """Resolved plugin settings (flat; one toggle per hook)."""

    # Where the vault lives when the environment does not say. Empty means
    # "only the environment", which is the normal case.
    vault_root: str = ""
    # Pull with rebase and push the vault around every hook commit. In GLOBAL_ONLY_KEYS.
    vault_sync: bool = False
    inject_enabled: bool = True
    sweep_enabled: bool = True
    sweep_model: str = DEFAULT_SWEEP_MODEL
    min_exchanges: int = DEFAULT_MIN_EXCHANGES
    min_user_messages: int = DEFAULT_MIN_USER_MESSAGES
    min_user_chars: int = DEFAULT_MIN_USER_CHARS
    # Persist the headless sweep's own `claude -p` session to ~/.claude/projects
    # so its API-token usage is auditable; false re-adds --no-session-persistence.
    sweep_save_transcript: bool = True
    sweep_timeout: int = DEFAULT_SWEEP_TIMEOUT
    # Where the hooks log. Empty means the XDG state root, which is the normal case.
    log_path: str = ""
    log_level: str = DEFAULT_LOG_LEVEL
    # Link this checkout's local entries (CLAUDE.local.md, skills, rules) to the vault at session start.
    local_link: bool = True

    @classmethod
    def load(
        cls, *, home: Path | None = None, project_dir: str | None = None
    ) -> SessionMemoryConfig:
        """Load and merge global then project config, never raising.

        Args:
            home: Override for the user home directory (tests). Defaults to
                Path.home().
            project_dir: The project root whose `.claude/` may override the
                global file; pass the CLAUDE_PROJECT_DIR value (or None to skip).
        """
        home = home or Path.home()
        merged: dict[str, dict[str, object]] = {}
        _overlay(merged, _read_toml(home / ".claude" / CONFIG_NAME))
        if project_dir:
            _overlay(
                merged,
                _read_toml(Path(project_dir) / ".claude" / CONFIG_NAME),
                skip=GLOBAL_ONLY_KEYS,
            )

        vault = merged.get("vault", {})
        inject = merged.get("inject", {})
        sweep = merged.get("sweep", {})
        local = merged.get("local", {})
        log = merged.get("log", {})
        return cls(
            vault_root=_as_str(vault.get("root"), default=""),
            vault_sync=_as_bool(vault.get("sync"), default=False),
            inject_enabled=_as_bool(inject.get("enabled"), default=True),
            sweep_enabled=_as_bool(sweep.get("enabled"), default=True),
            sweep_model=_as_str(sweep.get("model"), default=DEFAULT_SWEEP_MODEL),
            min_exchanges=_as_int(sweep.get("min_exchanges"), default=DEFAULT_MIN_EXCHANGES),
            min_user_messages=_as_int(
                sweep.get("min_user_messages"), default=DEFAULT_MIN_USER_MESSAGES
            ),
            min_user_chars=_as_int(sweep.get("min_user_chars"), default=DEFAULT_MIN_USER_CHARS),
            sweep_save_transcript=_as_bool(sweep.get("save_transcript"), default=True),
            sweep_timeout=_as_positive_int(sweep.get("timeout"), default=DEFAULT_SWEEP_TIMEOUT),
            local_link=_as_bool(local.get("link"), default=True),
            log_path=_as_str(log.get("path"), default=""),
            log_level=_as_choice(log.get("level"), LOG_LEVELS, default=DEFAULT_LOG_LEVEL),
        )


def sweeps_off(env: Mapping[str, str]) -> bool:
    """Report whether this session was started with automatic sweeps turned off."""
    return env.get(SWEEP_ENABLED_ENV, "").strip().lower() in SWEEP_OFF_VALUES


def _read_toml(path: Path) -> dict[str, object]:
    """Parse a TOML file, warning and returning {} on any failure."""
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except FileNotFoundError:
        return {}
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"sessionmemory: ignoring {path}: {exc}", file=sys.stderr)  # noqa: T201
        return {}


def _overlay(
    merged: dict[str, dict[str, object]],
    layer: dict[str, object],
    *,
    skip: frozenset[tuple[str, str]] = frozenset(),
) -> None:
    """Merge one config layer's five tables into `merged` per key, leaving out `skip`.

    The tables are `[vault]`, `[inject]`, `[sweep]`, `[local]`, and `[log]`.
    """
    for section in ("vault", "inject", "sweep", "local", "log"):
        table = layer.get(section)
        if isinstance(table, dict):
            merged.setdefault(section, {}).update(
                {k: v for k, v in table.items() if isinstance(k, str) and (section, k) not in skip}
            )


def _as_bool(value: object, *, default: bool) -> bool:
    """Coerce a config value to bool, falling back when it is not a bool."""
    return value if isinstance(value, bool) else default


def _as_int(value: object, *, default: int) -> int:
    """Coerce a config value to int, falling back on non-int/unparseable input."""
    # bool is an int subclass; exclude it so `enabled = true` never reads as 1.
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return default
    return default


def _as_positive_int(value: object, *, default: int) -> int:
    """Coerce a config value to an int above zero, falling back otherwise."""
    result = _as_int(value, default=default)
    return result if result > 0 else default


def _as_str(value: object, *, default: str) -> str:
    """Coerce a config value to str, falling back when it is not a string."""
    return value if isinstance(value, str) else default


def _as_choice(value: object, choices: frozenset[str], *, default: str) -> str:
    """Coerce a config value to one of `choices`, case-insensitively, else `default`."""
    if not isinstance(value, str):
        return default
    lowered = value.lower()
    return lowered if lowered in choices else default
