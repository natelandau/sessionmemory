"""Translate machine-specific paths in local entries the vault shares between machines.

The vault's copy of `settings.local.json` holds placeholders where a checkout's copy holds
its machine's home folder and checkout path, so a rule Claude Code wrote on one machine
matches on another whose home or checkout lives elsewhere. Translation works on the
file's text, which keeps its formatting and treats a file that is not valid JSON the same.

Linked entries are one file that every machine reads through a symlink, so they cannot be
translated. `first_foreign_home` finds the paths in them that only work on another machine.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

CHECKOUT_PLACEHOLDER = "{sessionmemory:checkout}"
HOME_PLACEHOLDER = "{sessionmemory:home}"

# Characters that continue a path segment, so `/Users/alex` never matches inside
# `/data/Users/alex`.
_SEGMENT_CHAR = r"[\w.\-]"
# What can follow a whole path in settings text: a separator, a closing quote or bracket,
# whitespace, a glob, a rule's `:` suffix, or a shell operator. Anything else, as in
# `/Users/alexis` or `/Users/alex+old`, continues the name.
_PATH_END = r"(?=[/\"'`\s)\]},:;*\\&|<>]|$)"
# After a home folder in prose, what makes it a longer name: a sentence's closing period
# ends the path, while `.old` continues it.
_NAME_CONTINUES = re.compile(r"[\w\-]|\.\w")
# Folders that hold home folders, and the folders in them that belong to no one person.
_HOME_PARENTS = frozenset({"Users", "home"})
_SHARED_HOMES = frozenset({"/Users/Shared", "/home/linuxbrew"})


def _json_text(path: Path) -> str:
    """Return a path as it appears inside a JSON string."""
    # Claude Code writes non-ASCII characters as they are, not as `\u` escapes.
    return json.dumps(str(path), ensure_ascii=False)[1:-1]


def _whole_path(path: Path) -> re.Pattern[str]:
    """Match `path` in JSON text only where it is a whole path, not part of a longer name."""
    return re.compile(rf"(?<!{_SEGMENT_CHAR}){re.escape(_json_text(path))}{_PATH_END}")


def to_vault(text: str, *, home: Path, checkout: Path) -> str:
    """Replace this machine's checkout and home paths with placeholders, for the vault's copy.

    The checkout goes first, since it usually sits under the home folder and the longer
    path must win. A checkout at the home folder itself is left to the home placeholder,
    so a home path never moves to wherever that project lives on another machine.

    Args:
        text (str): The checkout's settings text.
        home (Path): This machine's home folder.
        checkout (Path): The folder that holds the settings file's `.claude` folder.

    Returns:
        str: The text with each whole occurrence of either path replaced.
    """
    # A function replacement, so `re` never reads the placeholder as a template.
    if checkout != home:
        text = _whole_path(checkout).sub(lambda _: CHECKOUT_PLACEHOLDER, text)
    return _whole_path(home).sub(lambda _: HOME_PLACEHOLDER, text)


def to_checkout(text: str, *, home: Path, checkout: Path) -> str:
    """Fill the vault copy's placeholders with this machine's paths, for a checkout's copy.

    Args:
        text (str): The vault's settings text.
        home (Path): This machine's home folder.
        checkout (Path): The folder that holds the settings file's `.claude` folder.

    Returns:
        str: The text with each placeholder replaced by its path.
    """
    text = text.replace(CHECKOUT_PLACEHOLDER, _json_text(checkout))
    return text.replace(HOME_PLACEHOLDER, _json_text(home))


@dataclass(frozen=True)
class ForeignHome:
    """The first path in a text that names a home folder other than this machine's."""

    line: int
    path: str


def first_foreign_home(text: str, *, home: Path) -> ForeignHome | None:
    """Find the first home folder in `text` that belongs to another machine.

    Report it so a person can rewrite a shared file whose absolute path only works on the
    machine that wrote it. Only homes beside this machine's are considered, so a Linux
    server path such as `/home/ubuntu/app` in a note read on a Mac is never reported.

    Args:
        text (str): The file's text.
        home (Path): This machine's home folder.

    Returns:
        ForeignHome | None: The line, counted from 1, and the home folder, or None when
            there is none or this machine's home is not under `/Users` or `/home`.
    """
    parts = home.parts
    if len(parts) < 3 or parts[1] not in _HOME_PARENTS:  # noqa: PLR2004
        return None
    pattern = re.compile(rf"(?<!{_SEGMENT_CHAR})/{parts[1]}/{_SEGMENT_CHAR}+")
    own = str(home)
    for number, line in enumerate(text.splitlines(), start=1):
        for match in pattern.finditer(line):
            # This machine's home can hold characters the pattern stops at, as in
            # `/home/kim@corp.example`.
            end = match.start() + len(own)
            if line.startswith(own, match.start()) and not _NAME_CONTINUES.match(line, end):
                continue
            found = match.group(0).rstrip(".")
            if found != own and found not in _SHARED_HOMES:
                return ForeignHome(line=number, path=found)
    return None
