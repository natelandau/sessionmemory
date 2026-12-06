"""One field's vector index: the spec's `pages` table, plus a `chunks` table, in one SQLite file.

The index is derived from the pages beside it and can be deleted at any time. Freshness
is the sha256 of each file, so a page edited in any editor is re-embedded on the next
read, and every read refreshes first so nobody has to remember `reindex`.

There is no application lock. A page write is an atomic rename, SQLite serializes its
own writers, and a corrupt file is discarded and rebuilt rather than reported.

A field page embeds its first `PAGE_LIMIT` bytes. A page longer than that also stores one
vector per chunk in `chunks`, keyed by filename and ordinal and carrying the page's hash,
so a chunk row is recognizable as stale when another tool rewrites `pages` without
touching `chunks`. A page within the limit has no chunk rows. A `specs/` directory is
indexed the same way, with the same table and file name, but embeds
`specs.embedding_input`, a derived input of the title and headings, since a spec's body
is too long and too uniform to embed whole.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import itertools
import json
import math
import sqlite3
import struct
from functools import cached_property
from typing import TYPE_CHECKING, Any

from sessionmemory.lib import field, paths, specs

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sessionmemory.lib.embed import Embedder

# How many hits `search` returns unless the caller asks for another number.
DEFAULT_LIMIT = 10

# A median over fewer pages than this is noise, so a small field measures against the
# median background seen across the labeled queries instead.
MIN_BACKGROUND_PAGES = 8
FALLBACK_BACKGROUND = 0.49

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pages (
    filename      TEXT PRIMARY KEY,
    frontmatter   JSON NOT NULL,
    last_modified DATETIME NOT NULL,
    sha256_hash   BLOB NOT NULL,
    embedding     BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    filename    TEXT NOT NULL,
    ordinal     INTEGER NOT NULL,
    sha256_hash BLOB NOT NULL,
    embedding   BLOB NOT NULL,
    PRIMARY KEY (filename, ordinal)
);
"""


@dataclasses.dataclass(frozen=True)
class Hit:
    """One search result, nearest first when ordered by `distance`."""

    path: Path
    title: str
    summary: str
    distance: float
    status: str = ""


@dataclasses.dataclass(frozen=True)
class Ranked:
    """One page of a field with its distance to a query, before any cutoff."""

    filename: str
    frontmatter: str
    distance: float

    # Parsed on first use, since a search reads the frontmatter of only the pages it admits.
    @cached_property
    def meta(self) -> dict[str, Any]:
        """Return the page's frontmatter as stored in the index."""
        return json.loads(self.frontmatter)


@dataclasses.dataclass(frozen=True)
class Cutoffs:
    """The rule that decides which pages of a ranking are hits. See `FIELD_CUTOFFS`.

    Either test can be turned off on its own by setting it out of reach, a `min_margin` or
    `min_drop` of 1.0 or more. A `min_margin` of 0 admits every page within `max_distance`.
    """

    max_distance: float
    min_margin: float
    min_drop: float
    drop_window: int


# Measured with nomic-embed-text-v1.5 and `scripts/search_bench.py` on 220 labeled queries
# across six projects; the measurements are kept outside this repository. A page is a hit
# when it stands out from its field in either of two ways, since neither alone separates
# answers from unrelated queries:
#
# - The margin: it sits at least `min_margin` nearer than the field's median page. Relative
#   because phrasing a query as a question lowers every distance at once, and because a log,
#   which summarizes a whole session, sits near every query about its project.
# - The drop: it sits above the largest gap between neighbors among the nearest
#   `drop_window` pages, and that gap is at least `min_drop`. This finds the answer in a
#   small field of similar pages, where every page sits near the median and no answer can
#   clear the margin.
#
# `max_distance` caps both. Specs are embedded from a derived input rather than the whole
# page and spread wider, so they were measured apart from the fields.
FIELD_CUTOFFS = Cutoffs(max_distance=0.45, min_margin=0.17, min_drop=0.05, drop_window=5)
SPECS_CUTOFFS = Cutoffs(max_distance=0.42, min_margin=0.19, min_drop=0.02, drop_window=11)


@dataclasses.dataclass(frozen=True)
class Refresh:
    """What one refresh changed."""

    added: int
    updated: int
    removed: int
    unchanged: int


def index_path(field_dir: Path, embedder: Embedder) -> Path:
    """Return the index file for one field, named for the model that fills it."""
    return field_dir / f"{embedder.name}.sqlite3"


def connect(path: Path) -> sqlite3.Connection:
    """Open an index file, creating the table if the file is new."""
    conn = sqlite3.connect(path)
    try:
        conn.row_factory = sqlite3.Row
        # Imported here, since sqlite_vec pulls in numpy and most commands never open an index.
        import sqlite_vec

        conn.enable_load_extension(True)  # noqa: FBT003
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)  # noqa: FBT003
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.executescript(_SCHEMA)
    except BaseException:
        conn.close()
        raise
    return conn


def _vector_bytes(vector: list[float]) -> bytes:
    """Pack a vector as the float32 bytes sqlite-vec reads, matching its `serialize_float32`."""
    return struct.pack(f"{len(vector)}f", *vector)


def _open(path: Path) -> sqlite3.Connection:
    """Open the index, discarding and recreating a file SQLite cannot read."""
    try:
        return connect(path)
    except sqlite3.DatabaseError:
        path.unlink(missing_ok=True)
        path.with_name(f"{path.name}-journal").unlink(missing_ok=True)
        return connect(path)


def _is_specs(field_dir: Path) -> bool:
    return field_dir.name == paths.SPECS_DIR


def _embedding_text(path: Path, text: str, *, is_specs: bool) -> str:
    if is_specs:
        return specs.embedding_input(text, stem=path.stem)
    return field.truncate_utf8(text=text, limit=field.PAGE_LIMIT)


def _mtime_iso(path: Path) -> str:
    stamp = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.UTC)
    return stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rule_version(field_dir: Path) -> int:
    return specs.INPUT_VERSION if _is_specs(field_dir) else field.CHUNK_RULE_VERSION


def is_outdated(conn: sqlite3.Connection, field_dir: Path) -> bool:
    """Report whether an index was built under another input or chunk rule than the current one.

    Freshness is by file hash, so such an index would leave every unchanged page on vectors
    derived by the old rule. Call it to tell that index apart from one merely behind its pages.

    Args:
        conn: An open index of `field_dir`.
        field_dir: A field or a `specs/` directory.

    Returns:
        bool: True when the index's stamp is not `specs.INPUT_VERSION` for `specs/` or
            `field.CHUNK_RULE_VERSION` for a field.
    """
    return conn.execute("PRAGMA user_version").fetchone()[0] != _rule_version(field_dir)


@dataclasses.dataclass(frozen=True)
class _PendingPage:
    """A new or changed page, read and ready to embed."""

    filename: str
    frontmatter: str
    last_modified: str
    sha256_hash: bytes
    page_input: str
    chunk_inputs: list[str]


def _delete_rows(conn: sqlite3.Connection, filenames: list[str]) -> None:
    conn.executemany("DELETE FROM pages WHERE filename = ?", [(name,) for name in filenames])
    conn.executemany("DELETE FROM chunks WHERE filename = ?", [(name,) for name in filenames])


def _refresh(conn: sqlite3.Connection, field_dir: Path, embedder: Embedder) -> Refresh:
    is_specs = _is_specs(field_dir)
    # An index built under another rule is treated as empty here and wiped only after
    # embedding.
    outdated = is_outdated(conn=conn, field_dir=field_dir)
    stored = (
        {}
        if outdated
        else {
            row["filename"]: row["sha256_hash"]
            for row in conn.execute("SELECT filename, sha256_hash FROM pages")
        }
    )
    # A long page's chunks may lack its current hash when another writer replaced its
    # `pages` row, so a matching page hash alone does not make a long page fresh.
    chunked: set[tuple[str, bytes]] = (
        set()
        if outdated
        else {
            (row["filename"], row["sha256_hash"])
            for row in conn.execute("SELECT DISTINCT filename, sha256_hash FROM chunks")
        }
    )
    pending: list[_PendingPage] = []
    unchanged = 0
    seen: set[str] = set()
    for path in field.iter_pages(field_dir):
        seen.add(path.name)
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).digest()
        # The limit is on the file's bytes: replacement characters can push the decoded
        # text of a short page past it.
        is_long = len(raw) > field.PAGE_LIMIT and not is_specs
        if stored.get(path.name) == digest and (not is_long or (path.name, digest) in chunked):
            unchanged += 1
            continue
        # Hash the raw bytes so freshness tracks the file as written; a page saved
        # with invalid UTF-8 is still indexed rather than crashing the refresh.
        text = raw.decode("utf-8", errors="replace")
        pending.append(
            _PendingPage(
                filename=path.name,
                frontmatter=json.dumps(field.parse_page(path=path, raw=raw).meta),
                last_modified=_mtime_iso(path),
                sha256_hash=digest,
                page_input=_embedding_text(path=path, text=text, is_specs=is_specs),
                chunk_inputs=field.chunk_inputs(text) if is_long else [],
            )
        )

    # One call embeds every page input and chunk input, so the model batches across pages.
    # It runs before any write: the first write takes SQLite's write lock, which would lock
    # out a concurrent refresh for as long as the model takes to load and embed.
    vectors = embedder.encode_documents(
        [page.page_input for page in pending]
        + [chunk for page in pending for chunk in page.chunk_inputs]
    )
    # Page vectors come first, then every page's chunk vectors in page order.
    page_vectors = vectors[: len(pending)]
    chunk_rows: list[tuple[str, int, bytes, bytes]] = []
    offset = len(pending)
    for page in pending:
        page_chunk_vectors = vectors[offset : offset + len(page.chunk_inputs)]
        offset += len(page.chunk_inputs)
        chunk_rows.extend(
            (page.filename, ordinal, page.sha256_hash, _vector_bytes(vector))
            for ordinal, vector in enumerate(page_chunk_vectors)
        )

    gone = sorted(set(stored) - seen)
    if outdated:
        conn.execute("DELETE FROM pages")
        conn.execute("DELETE FROM chunks")
        conn.execute(f"PRAGMA user_version = {int(_rule_version(field_dir))}")
    # A pending page's `pages` row is replaced by the insert below, so deleting it here
    # matters only for its old chunks, which a page that shrank would otherwise keep.
    _delete_rows(conn=conn, filenames=[*gone, *(page.filename for page in pending)])
    conn.executemany(
        "INSERT OR REPLACE INTO pages (filename, frontmatter, last_modified, sha256_hash, embedding)"
        " VALUES (?, ?, ?, ?, ?)",
        [
            (
                page.filename,
                page.frontmatter,
                page.last_modified,
                page.sha256_hash,
                _vector_bytes(vector),
            )
            for page, vector in zip(pending, page_vectors, strict=True)
        ],
    )
    conn.executemany(
        "INSERT INTO chunks (filename, ordinal, sha256_hash, embedding) VALUES (?, ?, ?, ?)",
        chunk_rows,
    )
    conn.commit()
    added = sum(1 for page in pending if page.filename not in stored)
    return Refresh(
        added=added, updated=len(pending) - added, removed=len(gone), unchanged=unchanged
    )


def refresh(field_dir: Path, embedder: Embedder) -> Refresh:
    """Bring one field's index up to date with the pages beside it."""
    if not field_dir.is_dir():
        return Refresh(added=0, updated=0, removed=0, unchanged=0)
    conn = _open(index_path(field_dir, embedder))
    try:
        return _refresh(conn, field_dir, embedder)
    finally:
        conn.close()


def default_cutoffs(field_dir: Path) -> Cutoffs:
    """Return the measured cutoffs for searching `field_dir`.

    Args:
        field_dir (Path): The directory searched.

    Returns:
        Cutoffs: The specs cutoffs for `specs/` and the fields' cutoffs for the rest.
    """
    return SPECS_CUTOFFS if _is_specs(field_dir) else FIELD_CUTOFFS


def default_exclude(field_dir: Path) -> Callable[[dict[str, Any]], bool] | None:
    """Return the filter a search of `field_dir` applies unless asked to show everything.

    Args:
        field_dir (Path): The directory searched.

    Returns:
        Callable[[dict[str, Any]], bool] | None: `specs.is_retired` for `specs/`, which
            hides superseded and abandoned specs, and None for a field.
    """
    return specs.is_retired if _is_specs(field_dir) else None


def search(
    field_dir: Path,
    embedder: Embedder,
    query: str,
    *,
    limit: int,
    cutoffs: Cutoffs | None = None,
    exclude: Callable[[dict[str, Any]], bool] | None = None,
) -> list[Hit]:
    """Return the pages that stand out as nearest to `query`, nearest first, refreshing the index first.

    See `apply_cutoffs` for which pages count as hits. `cutoffs` defaults to the measured
    ones for `field_dir`.
    """
    hits = []
    for page in apply_cutoffs(
        rank_pages(field_dir, embedder, query),
        cutoffs or default_cutoffs(field_dir),
        limit=limit,
        exclude=exclude,
    ):
        status = page.meta.get("status")
        path = field_dir / page.filename
        if _is_specs(field_dir):
            try:
                text = path.read_bytes().decode("utf-8", errors="replace")
            except OSError:
                # The file went away after the refresh; a hit for it would point at nothing.
                continue
            title = specs.parse_spec(text, stem=path.stem).title
            summary = specs.hit_summary(text)
        else:
            title = page.meta.get("title")
            summary = page.meta.get("summary")
        hits.append(
            Hit(
                path=path,
                title=title if isinstance(title, str) else "",
                summary=summary if isinstance(summary, str) else "",
                distance=page.distance,
                status=status if isinstance(status, str) else "",
            )
        )
    return hits


def rank_pages(field_dir: Path, embedder: Embedder, query: str) -> list[Ranked]:
    """Return every page of a field with its distance to `query`, nearest first, refreshing the index first.

    A page's distance is the nearest of its page vector and its chunk vectors, so a long
    page is found by any one section. A chunk counts only while its hash equals its page's
    hash, so chunks outlived by a `pages` row another tool rewrote never rank a page.

    No cutoff applies, so `apply_cutoffs` can measure the field's median against every page.
    """
    if not field_dir.is_dir():
        return []
    conn = _open(index_path(field_dir, embedder))
    try:
        _refresh(conn, field_dir, embedder)
        rows = conn.execute(
            """
            SELECT filename, frontmatter, MIN(distance) AS distance
            FROM (
                SELECT filename, frontmatter, vec_distance_cosine(embedding, :query) AS distance
                FROM pages
                UNION ALL
                SELECT c.filename, p.frontmatter, vec_distance_cosine(c.embedding, :query)
                FROM chunks AS c JOIN pages AS p
                  ON p.filename = c.filename AND p.sha256_hash = c.sha256_hash
            )
            GROUP BY filename
            ORDER BY distance, filename
            """,
            {"query": _vector_bytes(embedder.encode_query(query))},
        ).fetchall()
    finally:
        conn.close()
    return [
        Ranked(
            filename=row["filename"],
            frontmatter=row["frontmatter"],
            distance=float(row["distance"]),
        )
        for row in rows
    ]


def apply_cutoffs(
    ranking: list[Ranked],
    cutoffs: Cutoffs,
    *,
    limit: int,
    exclude: Callable[[dict[str, Any]], bool] | None = None,
) -> list[Ranked]:
    """Return the pages of a full ranking that count as hits, nearest first.

    A hit stands out by the margin or by the drop (see the module constants), within
    `max_distance`. A cutoff rather than a bare top-k, so a query nothing answers returns
    nothing instead of the nearest pages dressed up as hits. A `min_margin` of 0 admits
    every page within `max_distance`. `exclude` drops a page by its frontmatter after the
    median is measured and before the drop is, so a dropped page never uses up `limit` and
    never decides where the break falls.

    Args:
        ranking (list[Ranked]): Every page of the field, as `rank_pages` returns it.
        cutoffs (Cutoffs): The rule, usually `default_cutoffs` for the directory ranked.
        limit (int): The most hits to return.
        exclude (Callable[[dict[str, Any]], bool] | None): Drops a page by its frontmatter.

    Returns:
        list[Ranked]: At most `limit` hits.
    """
    background = (
        _median_distance(ranking) if len(ranking) >= MIN_BACKGROUND_PAGES else FALLBACK_BACKGROUND
    )
    # A margin of 0 turns the margin off, leaving only `max_distance`.
    margin_ceiling = background - cutoffs.min_margin if cutoffs.min_margin > 0 else math.inf
    # The drop is measured over the pages a caller can see, so an excluded page can neither
    # make the break nor hide one.
    visible = (page for page in ranking if exclude is None or not exclude(page.meta))
    nearest = list(itertools.islice(visible, cutoffs.drop_window))
    above_drop = _above_largest_drop(nearest, min_drop=cutoffs.min_drop)
    # The ranking is nearest first, so the admitted pages are a leading run.
    admitted = itertools.takewhile(
        lambda pair: (
            pair[1].distance <= cutoffs.max_distance
            and (pair[1].distance <= margin_ceiling or pair[0] < above_drop)
        ),
        enumerate(itertools.chain(nearest, visible)),
    )
    return [page for _index, page in itertools.islice(admitted, limit)]


def _median_distance(ranking: list[Ranked]) -> float:
    """Return the median distance of a ranking that is already nearest first, without sorting."""
    middle = len(ranking) // 2
    if len(ranking) % 2:
        return ranking[middle].distance
    return (ranking[middle - 1].distance + ranking[middle].distance) / 2


def _above_largest_drop(nearest: list[Ranked], *, min_drop: float) -> int:
    """Return how many leading pages sit above the largest gap between neighbors in `nearest`.

    Zero when that gap is under `min_drop`, so a ranking with no clear break admits
    nothing by the drop.
    """
    gaps = [after.distance - before.distance for before, after in itertools.pairwise(nearest)]
    if not gaps:
        return 0
    largest = max(gaps)
    return gaps.index(largest) + 1 if largest >= min_drop else 0


def forget(field_dir: Path, embedder: Embedder, filename: str) -> None:
    """Drop one page's row and chunks, so a deleted page stops matching before the next refresh."""
    path = index_path(field_dir, embedder)
    if not path.is_file():
        return
    conn = _open(path)
    try:
        _delete_rows(conn=conn, filenames=[filename])
        conn.commit()
    finally:
        conn.close()
