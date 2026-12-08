"""A project's session logs: one page per session, replaced whole on every write.

The body is replaced rather than appended to, so a caller sends all of it every time
and repeated calls are idempotent. Logs are a field of their own so they can be
searched on request without diluting the learnings field.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import subprocess
import sys
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sessionmemory.lib import field, paths

if TYPE_CHECKING:
    from pathlib import Path

SESSION_FIELD = "session_id"
MACHINE_FIELD = "machine"
URL_FIELD = "session_url"
SCUTIL_TIMEOUT_SECONDS = 2

_ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")


@dataclass(frozen=True)
class Upserted:
    """Where the log landed, and whether this call created it."""

    path: Path
    created: bool


def find_session_log(vault: Path, slug: str, session_id: str) -> field.Page | None:
    """Return the page already recording this session, if any."""
    for path in field.iter_pages(paths.logs_dir(vault, slug)):
        page = field.read_page(path)
        if page.meta.get(SESSION_FIELD) == session_id:
            return page
    return None


def _macos_local_hostname() -> str:
    """Return a Mac's local hostname, or '' off macOS or when it cannot be read.

    A Mac's hostname can be assigned by whichever network it is on, so one laptop would
    carry a different name per network. The local hostname is set in System Settings and
    stays put.
    """
    if sys.platform != "darwin":
        return ""
    try:
        result = subprocess.run(
            ["scutil", "--get", "LocalHostName"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=SCUTIL_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def machine_name() -> str:
    """Name the computer that ran this session, so a reader elsewhere knows where its transcript is.

    Claude Code keeps a transcript only on the machine that ran the session, and the vault
    syncs to others, so the log names that machine rather than a path. A Mac is named by
    its local hostname, anything else by its hostname cut at the first dot, so
    `studio.local` and `studio.example.com` both read as `studio`; an IP address is kept
    whole, since its first part names nothing. A host that calls itself `localhost` gets
    no name, since that names every machine.
    """
    hostname = _macos_local_hostname() or socket.gethostname()
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        short_name = hostname.partition(".")[0]
        return "" if short_name.lower() == "localhost" else short_name
    return hostname


def log_date(title: str, today: str) -> str:
    """The day a log is filed under: the first date its title names, else `today`.

    A log records a session, and the sweep titles it for the moment the session began,
    so a session that runs past midnight is swept on a day its title does not name.
    Filing it under the title's date keeps the filename from carrying both.
    """
    match = _ISO_DATE.search(title)
    return match.group(0) if match else today


def upsert_log(  # noqa: PLR0913
    vault: Path,
    *,
    slug: str,
    session_id: str,
    title: str,
    summary: str,
    body: str,
    now: str,
    today: str,
    machine: str = "",
    session_url: str = "",
) -> Upserted:
    """Write this session's log, replacing the page it already has rather than adding one.

    `machine` and `session_url` are written only when given, and an update never clears
    a field the page already carries, since a later sweep of the same session may be
    handed less than the first one was.
    """
    source = {
        key: value for key, value in ((MACHINE_FIELD, machine), (URL_FIELD, session_url)) if value
    }
    existing = find_session_log(vault, slug, session_id)
    if existing is not None:
        meta = dict(existing.meta)
        meta.update({"title": title, "summary": summary, "updated": now, **source})
        field.write_page(existing.path, meta, body)
        return Upserted(path=existing.path, created=False)

    day = log_date(title, today)
    stem = field.dated_stem(title, day)
    path = field.claim_filename(paths.logs_dir(vault, slug), title, stem=stem)
    meta = {
        "title": title,
        "uuid": str(uuid.uuid4()),
        "summary": summary,
        "created": now,
        "updated": now,
        SESSION_FIELD: session_id,
        **source,
    }
    field.write_page(path, meta, body)
    return Upserted(path=path, created=True)
