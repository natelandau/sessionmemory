"""A page in a field: a markdown file with optional YAML frontmatter in a flat directory.

This is the one place a page's shape is known. The filename rule, the debris rule, and
the 8KB soft limit come from the memoryfield spec, and a page without frontmatter is a
valid page there, so `read_page` never refuses one. A page over the limit keeps its
first 8KB as its own vector and is also embedded in chunks (`chunk_inputs`), so text past
the limit can still be found.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from itertools import islice
from typing import TYPE_CHECKING, Any

from sessionmemory.lib import atomic
from sessionmemory.lib.frontmatter import FrontmatterError, parse, serialize
from sessionmemory.lib.ids import (
    DATE_PREFIX_WIDTH,
    MAX_ID_LENGTH,
    id_candidates,
    slugify,
    strip_date,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

PAGE_LIMIT = 8192
# Bump whenever `chunk_inputs`, `chunk_header`, `chunk_body`, or a field page's embedding
# input changes what it derives from the same text. Freshness is by file hash, so without
# this an unchanged page would keep vectors built under the old rule. A bump rebuilds every
# field index and every specs index, since specs share the chunk rule.
CHUNK_RULE_VERSION = 2

# An ATX heading line. A bare `#` counts, as CommonMark reads it as an empty heading.
HEADING_LINE = re.compile(r"^#{1,6}(?:\s|$)")
# A code fence line, which opens or closes a block where a `#` line is code, not a heading.
_FENCE_LINE = re.compile(r"^ {0,3}(`{3,}|~{3,})")

_PAGE_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.md$")
_DEBRIS_NAMES = frozenset({".DS_Store", "desktop.ini", "Thumbs.db"})
_MAX_CLAIM_ATTEMPTS = 1000


class PageError(ValueError):
    """Raised when a page cannot be created as asked."""


@dataclass(frozen=True)
class Page:
    """One page as read from disk."""

    path: Path
    meta: dict[str, Any]
    body: str

    def _text(self, key: str) -> str:
        value = self.meta.get(key)
        return value if isinstance(value, str) else ""

    @property
    def title(self) -> str:
        """The page's title, or empty."""
        return self._text("title")

    @property
    def uuid(self) -> str:
        """The page's uuid, or empty."""
        return self._text("uuid")

    @property
    def summary(self) -> str:
        """The page's one-line summary, or empty."""
        return self._text("summary")

    @property
    def created(self) -> str:
        """The page's creation datetime, or empty."""
        return self._text("created")

    @property
    def updated(self) -> str:
        """The page's last-updated datetime, or empty."""
        return self._text("updated")

    @property
    def size(self) -> int:
        """The file's size in bytes."""
        return self.path.stat().st_size


def is_page_name(name: str) -> bool:
    """Report whether a filename conforms to the spec's page filename rule."""
    return _PAGE_NAME.match(name) is not None


def is_debris(name: str) -> bool:
    """Report whether a filename is sync, editor, or OS debris the spec says to ignore."""
    return name in _DEBRIS_NAMES or ".sync-conflict-" in name or name.endswith("~")


def iter_pages(directory: Path) -> list[Path]:
    """List the pages in one field, sorted by name.

    Only conformant names at the top level count; the spec forbids indexing pages in
    sub-directories, and a non-conformant name is reported by `doctor` rather than read.
    """
    if not directory.is_dir():
        return []
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and not is_debris(path.name) and is_page_name(path.name)
    )


def read_page(path: Path) -> Page:
    """Read a page, tolerating a missing frontmatter block or invalid UTF-8."""
    return parse_page(path=path, raw=path.read_bytes())


def parse_page(path: Path, raw: bytes) -> Page:
    """Build a page from bytes already read, so a caller that hashed them need not read twice.

    Args:
        path: Where the bytes were read from.
        raw: The file's bytes. Invalid UTF-8 is replaced, and a missing or broken
            frontmatter block leaves the whole text as the body.

    Returns:
        Page: The parsed page.
    """
    return parse_text(path=path, text=raw.decode("utf-8", errors="replace"))


def parse_text(path: Path, text: str) -> Page:
    """Build a page from text already decoded, so a caller that needs the text decodes once.

    Args:
        path: Where the text was read from.
        text: The file's decoded text. A missing or broken frontmatter block leaves the
            whole text as the body.

    Returns:
        Page: The parsed page.
    """
    try:
        meta, body = parse(text)
    except FrontmatterError:
        return Page(path=path, meta={}, body=text)
    return Page(path=path, meta=meta, body=body)


def _already_says(path: Path, meta: Mapping[str, Any], body: str) -> bool:
    try:
        current_meta, current_body = parse(path.read_text(encoding="utf-8"))
    except (OSError, FrontmatterError, UnicodeDecodeError):
        return False
    return current_meta == dict(meta) and current_body.rstrip() == body.rstrip()


def write_page(path: Path, meta: Mapping[str, Any], body: str) -> None:
    """Write a page atomically, leaving a file that already says this untouched.

    A formatter restyles frontmatter quoting and spacing; comparing parsed content rather
    than bytes keeps this CLI and a formatter from trading edits forever.
    """
    if _already_says(path, meta, body):
        return
    atomic.write_text(path, serialize(meta, body))


def claim_filename(directory: Path, title: str, *, stem: str | None = None) -> Path:
    """Create an empty file for a new page, taking the first free name.

    Exclusive creation is the gate, so two writers racing for one title get two files.

    Raises:
        PageError: If the title yields no slug or no name is free.
    """
    if stem is None:
        try:
            stem = slugify(title)
        except ValueError as error:
            raise PageError(str(error)) from error
    taken = {path.stem for path in iter_pages(directory)}
    for candidate in islice(id_candidates(stem, taken), _MAX_CLAIM_ATTEMPTS):
        path = directory / f"{candidate}.md"
        if atomic.claim(path):
            return path
    msg = f"no free filename for {stem!r} in {directory}"
    raise PageError(msg)


def _fill(path: Path, meta: dict[str, Any], body: str) -> Path:
    """Write a freshly claimed file, releasing the claim if the write does not land."""
    try:
        atomic.write_text(path, serialize(meta, body))
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _create(directory: Path, meta: dict[str, Any], body: str, *, stem: str | None) -> Path:
    return _fill(claim_filename(directory, str(meta["title"]), stem=stem), meta, body)


def new_page(directory: Path, *, title: str, summary: str, body: str, now: str) -> Path:
    """Create a memory page with the five fields the spec defines."""
    meta = {
        "title": title,
        "uuid": str(uuid.uuid4()),
        "summary": summary,
        "created": now,
        "updated": now,
    }
    return _create(directory, meta, body, stem=None)


def new_document(
    directory: Path,
    *,
    title: str,
    body: str,
    now: str,
    day: str,
    status: str | None = None,
    summary: str | None = None,
) -> Path:
    """Create a spec or plan: a titled, dated file that is not a memory page.

    The filename leads with `day`, so a directory listing reads in the order the
    documents were written. `day` is passed rather than sliced from `now` because the
    timestamp is UTC and the date a person reads in a filename follows their own clock.

    Raises:
        PageError: If the title yields no slug or no name is free.
    """
    meta = {"title": title}
    if summary:
        meta["summary"] = summary
    meta |= {"created": now, "updated": now}
    if status is not None:
        meta["status"] = status
    return _create(directory, meta, body, stem=dated_stem(title, day))


def new_living_document(directory: Path, *, title: str, body: str, now: str) -> Path:
    """Create a reference doc or runbook: a titled, undated file kept current by editing in place.

    The name is the title's slug alone, since a date would claim an age the doc stops
    having at its first edit. A taken name is refused rather than suffixed, because a
    second copy of a living doc splits it into two that drift apart.

    Raises:
        PageError: If the title yields no slug or the name is taken.
    """
    try:
        stem = slugify(title)
    except ValueError as error:
        raise PageError(str(error)) from error
    path = directory / f"{stem}.md"
    if not atomic.claim(path):
        existing = read_page(path).title
        if existing and existing != title:
            # Two titles can share a slug once it is cut to the id limit.
            msg = f"{path.name} in {directory} already holds {existing!r}; choose another title"
        else:
            msg = f"{path.name} already exists in {directory}; edit it instead"
        raise PageError(msg)
    return _fill(path, {"title": title, "created": now, "updated": now}, body)


def dated_stem(title: str, day: str) -> str:
    """Return `<day>-<slug>`, with the slug shortened so the whole stem fits the id limit.

    Raises:
        PageError: If the title yields no slug.
    """
    try:
        slug = slugify(strip_date(title, day), max_length=MAX_ID_LENGTH - DATE_PREFIX_WIDTH)
    except ValueError as error:
        raise PageError(str(error)) from error
    return f"{day}-{slug}"


def truncate_utf8(text: str, limit: int) -> str:
    """Return the first `limit` bytes of `text`, never splitting a character."""
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    return encoded[:limit].decode("utf-8", errors="ignore")


def _byte_length(text: str) -> int:
    return len(text.encode("utf-8"))


def chunk_header(lines: Sequence[str]) -> str:
    """Build the text that leads every chunk so each one carries the page's identity.

    Args:
        lines: Header lines such as a title and a summary. Empty strings are skipped.

    Returns:
        The lines joined by newlines, cut to half of `PAGE_LIMIT`, then a blank line. Empty
        when every line is empty.
    """
    kept = [line for line in lines if line]
    if not kept:
        return ""
    separator = "\n\n"
    return truncate_utf8(text="\n".join(kept), limit=PAGE_LIMIT // 2 - len(separator)) + separator


def _split_before_headings(lines: list[str]) -> list[str]:
    sections: list[list[str]] = [[]]
    open_fence: str | None = None
    for line in lines:
        fence = _FENCE_LINE.match(line)
        if fence and open_fence is None:
            open_fence = fence[1]
        # A closing fence uses the opening fence's character, at least as many times.
        elif (
            fence
            and open_fence is not None
            and fence[1][0] == open_fence[0]
            and len(fence[1]) >= len(open_fence)
        ):
            open_fence = None
        elif open_fence is None and HEADING_LINE.match(line) and sections[-1]:
            sections.append([])
        sections[-1].append(line)
    return ["".join(section) for section in sections]


def _split_paragraphs(text: str) -> list[str]:
    paragraphs: list[list[str]] = [[]]
    for line in text.splitlines(keepends=True):
        paragraphs[-1].append(line)
        if not line.strip():
            paragraphs.append([])
    return ["".join(paragraph) for paragraph in paragraphs if paragraph]


def _split_line(line: str, budget: int) -> list[tuple[str, int]]:
    """Cut one line into slices of at most `budget` bytes, each with its size in bytes."""
    encoded = line.encode("utf-8")
    slices: list[tuple[str, int]] = []
    start = 0
    while start < len(encoded):
        end = min(start + budget, len(encoded))
        # Back up off UTF-8 continuation bytes so no slice splits a character.
        while end < len(encoded) and encoded[end] & 0xC0 == 0x80:  # noqa: PLR2004
            end -= 1
        slices.append((encoded[start:end].decode("utf-8"), end - start))
        start = end
    return slices


def _fit_pieces(text: str, budget: int) -> list[tuple[str, int]]:
    """Split `text` into pieces within `budget`, at the coarsest boundary that fits.

    Each piece comes with its size in bytes, so packing need not encode it again.
    """
    text_size = _byte_length(text)
    if text_size <= budget:
        return [(text, text_size)]
    pieces: list[tuple[str, int]] = []
    for paragraph in _split_paragraphs(text):
        paragraph_size = _byte_length(paragraph)
        if paragraph_size <= budget:
            pieces.append((paragraph, paragraph_size))
            continue
        for line in paragraph.splitlines(keepends=True):
            line_size = _byte_length(line)
            pieces.extend(
                _split_line(line=line, budget=budget) if line_size > budget else [(line, line_size)]
            )
    return pieces


def _pack(pieces: list[tuple[str, int]], budget: int) -> list[str]:
    """Join consecutive pieces greedily into runs of at most `budget` bytes."""
    runs: list[str] = []
    current: list[str] = []
    current_size = 0
    for piece, piece_size in pieces:
        if current and current_size + piece_size > budget:
            runs.append("".join(current))
            current, current_size = [], 0
        current.append(piece)
        current_size += piece_size
    if current:
        runs.append("".join(current))
    return runs


def chunk_inputs(text: str) -> list[str]:
    """Split a long page into embedding inputs so text past `PAGE_LIMIT` is searchable.

    Each input is the page's title and summary followed by a run of the body, cut by
    `chunk_body`. Call it for the extra vectors only: a page within the limit needs none,
    and its own vector already covers all of it.

    Args:
        text: The page's full file text, frontmatter included.

    Returns:
        The inputs in page order, or an empty list when `text` fits in `PAGE_LIMIT`.
    """
    if _byte_length(text) <= PAGE_LIMIT:
        return []
    try:
        meta, body = parse(text)
    except FrontmatterError:
        meta, body = {}, text
    lines = [
        value for key in ("title", "summary") if isinstance(value := meta.get(key), str) and value
    ]
    return chunk_body(body=body, header=chunk_header(lines))


def chunk_body(body: str, *, header: str) -> list[str]:
    """Split a body into embedding inputs of at most `PAGE_LIMIT` bytes, at any body size.

    Each input is `header` followed by a run of the body cut at headings, then blank lines,
    then lines, then characters, so a chunk keeps whole sections where it can.

    Args:
        body: The page text without frontmatter.
        header: The text that leads every chunk, from `chunk_header`.

    Returns:
        The inputs in page order, or an empty list when `body` is blank.
    """
    if not body.strip():
        return []
    budget = PAGE_LIMIT - _byte_length(header)

    pieces = [
        piece
        for section in _split_before_headings(body.splitlines(keepends=True))
        for piece in _fit_pieces(text=section, budget=budget)
    ]
    return [header + run for run in _pack(pieces=pieces, budget=budget)]
