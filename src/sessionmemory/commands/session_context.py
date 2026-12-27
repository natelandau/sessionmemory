"""The `session-context` command: what a project's session should start with."""

from __future__ import annotations

from pathlib import Path  # noqa: TC003

import typer

from sessionmemory.commands._common import (
    CWD_OPTION,
    JSON_OPTION,
    emit_json,
    emit_value,
    require_registered,
    require_vault,
)
from sessionmemory.lib import inject

CLI_NAME = typer.Option("sessionmemory", "--cli-name", help="How the guidance names this CLI.")
# Deprecated: plugins older than this CLI still pass it.
DEPRECATED_COMMAND_OPTION = typer.Option("", "--command", hidden=True)


def session_context_command(
    cwd: Path | None = CWD_OPTION,
    cli_name: str = CLI_NAME,
    command: str = DEPRECATED_COMMAND_OPTION,
    *,
    as_json: bool = JSON_OPTION,
) -> None:
    """Print what this project's session should start with."""
    vault = require_vault()
    slug, resolved = require_registered(vault, cwd)
    injection = inject.build(
        vault, slug, reviewed=resolved.project.reviewed if resolved.project else None
    )
    cli_name = command or cli_name
    if as_json:
        emit_json(inject.payload(injection, command=cli_name))
        return
    emit_value(inject.render(injection, command=cli_name))
