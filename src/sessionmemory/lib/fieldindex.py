"""One field's vector index: the spec's `pages` table, plus a `chunks` table, in one SQLite file.

The index is derived from the pages beside it and can be deleted at any time. Freshness
is the sha256 of each file, so a page edited in any editor is re-embedded on the next
read, and every read refreshes first so nobody has to remember `reindex`.

There is no application lock. A page write is an atomic rename, SQLite serializes its
own writers, and a corrupt file is discarded and rebuilt rather than reported.

A field page embeds its first `PAGE_LIMIT` bytes. A page longer than that also stores
one vector per chunk in `chunks`, keyed by filename and ordinal and carrying the page's
hash, so a chunk row is recognizable as stale when another tool rewrites `pages` without
touching `chunks`. A page within the limit has no chunk rows. A `specs/` directory is
indexed the same way, with the same tables and file name, but its page vector embeds
`specs.embedding_input`, a derived summary input, and every spec with a non-blank body
is chunked at any size, so a passage the headings do not name is still found.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import hashlib
import itertools
import json
import math
import sqlite3
import statistics
import struct
from functools import cached_property
from typing import TYPE_CHECKING, Any, Literal

from sessionmemory.lib import field, keywords, paths, specs

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from sessionmemory.lib.embed import Embedder

# How many hits `search` returns unless the caller asks for another number.
DEFAULT_LIMIT = 10

# A median over fewer pages than this is noise, so a small field measures against the
# median background seen across the labeled queries instead. Every bench/ field holds at
# least this many pages, so bench/README.md measures the median rule, not this fallback.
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


# Which rule admitted a page: its meaning (vector distance) or its exact words.
MatchedBy = Literal["meaning", "words"]

# Reciprocal rank fusion constant, and the bonus a page ranked first in either list receives.
_FUSION_CONSTANT = 60
_FIRST_RANK_BONUS = 0.05


@dataclasses.dataclass(frozen=True)
class Hit:
    """One search result, nearest first when ordered by `distance`."""

    path: Path
    title: str
    summary: str
    distance: float
    status: str = ""
    matched_by: tuple[MatchedBy, ...] = ("meaning",)


@dataclasses.dataclass(frozen=True)
class Ranked:
    """One page of a field with its distance to a query, before any cutoff."""

    filename: str
    frontmatter: str
    distance: float
    words: keywords.WordMatch | None = None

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
    words: keywords.WordCutoffs = keywords.WORDS_OFF


@dataclasses.dataclass(frozen=True)
class Admitted:
    """A page that counts as a hit, with the rules that admitted it."""

    page: Ranked
    matched_by: tuple[MatchedBy, ...]


# Measured with nomic-embed-text-v1.5 and `scripts/search_bench.py` on the labeled queries
# in bench/fixture.toml, with the results in bench/README.md. A page is a hit when it stands
# out from its field in either of two ways, since neither alone separates answers from
# unrelated queries:
#
# - The margin: it sits at least `min_margin` nearer than the field's median page. Relative
#   because phrasing a query as a question lowers every distance at once, and because a log,
#   which summarizes a whole session, sits near every query about its project.
# - The drop: it sits above the largest gap between neighbors among the nearest
#   `drop_window` pages, and that gap is at least `min_drop`. This finds the answer in a
#   small field of similar pages, where every page sits near the median and no answer can
#   clear the margin.
#
# `max_distance` caps both. Spec hits are scored against a summary vector and body chunks, and
# spread wider, so they were measured apart from the fields.
#
# A page is also a hit when it holds the query's exact words, since an identifier, flag, or
# error string has no useful position in meaning space. Learnings and logs admit a page when
# its rarest query term appears in at most two pages; specs admit a page holding every query
# term. Both join the meaning hits as a union and require the page to hold an identifier-shaped
# query term. Without that requirement a plain English query admits an unrelated long log that
# happens to contain all of its common words. Against the meaning rule alone on 272 labeled
# queries, the word rule leaves 41 misses in learnings and logs where the meaning rule alone
# leaves 83, and 5 in specs where it leaves 9, with no false hit or precision lost in any row,
# at about 4 to 5 ms more per search.
FIELD_CUTOFFS = Cutoffs(
    max_distance=0.45,
    min_margin=0.17,
    min_drop=0.05,
    drop_window=5,
    words=keywords.WordCutoffs(
        rule=keywords.WordRule.RARE_TERM,
        max_pages=2,
        tokenizer=keywords.TOKENIZERS[0],
        combination=keywords.Combination.UNION,
        requires_identifier_term=True,
    ),
)
SPECS_CUTOFFS = Cutoffs(
    max_distance=0.42,
    min_margin=0.19,
    min_drop=0.02,
    drop_window=11,
    words=keywords.WordCutoffs(
        rule=keywords.WordRule.ALL_TERMS,
        tokenizer=keywords.TOKENIZERS[0],
        combination=keywords.Combination.UNION,
        requires_identifier_term=True,
    ),
)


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


def _mtime_iso(path: Path) -> str:
    stamp = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.UTC)
    return stamp.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rule_version(field_dir: Path) -> int:
    return specs.INDEX_VERSION if _is_specs(field_dir) else field.CHUNK_RULE_VERSION


def is_outdated(conn: sqlite3.Connection, field_dir: Path) -> bool:
    """Report whether an index was built under another input or chunk rule than the current one.

    Freshness is by file hash, so such an index would leave every unchanged page on vectors
    derived by the old rule. Call it to tell that index apart from one merely behind its pages.

    Args:
        conn: An open index of `field_dir`.
        field_dir: A field or a `specs/` directory.

    Returns:
        bool: True when the index's stamp is not `specs.INDEX_VERSION` for `specs/` or
            `field.CHUNK_RULE_VERSION` for a field.
    """
    return conn.execute("PRAGMA user_version").fetchone()[0] != _rule_version(field_dir)


@dataclasses.dataclass(frozen=True)
class _StalePage:
    """A new or changed page, with the bytes its hash was taken from."""

    path: Path
    raw: bytes
    sha256_hash: bytes
    # Taken right after the read, so a page removed while others are hashed cannot fail
    # the refresh and the time matches the bytes stored.
    last_modified: str


@dataclasses.dataclass(frozen=True)
class _PendingPage:
    """A new or changed page, read and ready to embed."""

    filename: str
    frontmatter: str
    last_modified: str
    sha256_hash: bytes
    page_input: str
    chunk_inputs: list[str]


def _expects_chunks(path: Path, raw: bytes, *, is_specs: bool) -> bool:
    """Report whether the chunk function for this page returns any chunks, without running it.

    It must agree with `_pending_page`'s chunks exactly: a page that expects chunks but
    gets none never reads as fresh and is re-embedded on every refresh.
    """
    if is_specs:
        return bool(specs.body_after_frontmatter(raw.decode("utf-8", errors="replace")).strip())
    return _over_page_limit(raw) and bool(field.parse_page(path=path, raw=raw).body.strip())


def _over_page_limit(raw: bytes) -> bool:
    # The limit is on the file's bytes: replacement characters can push the decoded
    # text of a short page past it.
    return len(raw) > field.PAGE_LIMIT


@dataclasses.dataclass(frozen=True)
class _IndexedHashes:
    """The hashes an index holds, read once so every page's freshness is a lookup."""

    pages: dict[str, bytes]
    # A chunked page's chunks may lack its current hash when another writer replaced its
    # `pages` row, so a matching page hash alone does not make such a page fresh.
    chunks: set[tuple[str, bytes]]


def _indexed_hashes(conn: sqlite3.Connection) -> _IndexedHashes:
    return _IndexedHashes(
        pages={
            row["filename"]: row["sha256_hash"]
            for row in conn.execute("SELECT filename, sha256_hash FROM pages")
        },
        # Every chunked page has an ordinal-0 row, and all of a page's chunks carry one
        # hash, so one row per page answers the lookup.
        chunks={
            (row["filename"], row["sha256_hash"])
            for row in conn.execute("SELECT filename, sha256_hash FROM chunks WHERE ordinal = 0")
        },
    )


def _is_fresh(
    path: Path, raw: bytes, digest: bytes, *, indexed: _IndexedHashes, is_specs: bool
) -> bool:
    if indexed.pages.get(path.name) != digest:
        return False
    # Checked before `_expects_chunks` so an unchanged, chunked page is never decoded.
    if (path.name, digest) in indexed.chunks:
        return True
    return not _expects_chunks(path=path, raw=raw, is_specs=is_specs)


@dataclasses.dataclass(frozen=True)
class _RefreshPlan:
    """What a refresh of one index must change, found by hashing pages without embedding."""

    outdated: bool
    indexed: _IndexedHashes
    stale: list[_StalePage]
    unchanged: int
    gone: list[str]
    # Every page's bytes, so a search that also matches words reads each page once.
    raw: dict[str, bytes]


def _plan_refresh(conn: sqlite3.Connection, field_dir: Path) -> _RefreshPlan:
    is_specs = _is_specs(field_dir)
    outdated = is_outdated(conn=conn, field_dir=field_dir)
    # An index built under another rule reads as empty, so every page is stale.
    indexed = _IndexedHashes(pages={}, chunks=set()) if outdated else _indexed_hashes(conn)
    stale: list[_StalePage] = []
    unchanged = 0
    seen: set[str] = set()
    pages_raw: dict[str, bytes] = {}
    for path in field.iter_pages(field_dir):
        seen.add(path.name)
        raw = path.read_bytes()
        pages_raw[path.name] = raw
        digest = hashlib.sha256(raw).digest()
        if _is_fresh(path=path, raw=raw, digest=digest, indexed=indexed, is_specs=is_specs):
            unchanged += 1
        else:
            stale.append(
                _StalePage(path=path, raw=raw, sha256_hash=digest, last_modified=_mtime_iso(path))
            )
    return _RefreshPlan(
        outdated=outdated,
        indexed=indexed,
        stale=stale,
        unchanged=unchanged,
        gone=sorted(set(indexed.pages) - seen),
        raw=pages_raw,
    )


def is_behind(conn: sqlite3.Connection, field_dir: Path) -> bool:
    """Report whether a refresh of this index would change anything.

    Applies the same freshness rule as a refresh without embedding, so a health check can
    report an index behind its pages at the cost of hashing them.

    Args:
        conn: An open index of `field_dir`.
        field_dir: A field or a `specs/` directory.

    Returns:
        bool: True when the index was built under another rule, lacks a page or a page's
            chunks, holds an old hash, or lists a page that is gone.
    """
    plan = _plan_refresh(conn=conn, field_dir=field_dir)
    return plan.outdated or bool(plan.stale) or bool(plan.gone)


def _pending_page(stale: _StalePage, *, is_specs: bool) -> _PendingPage:
    path = stale.path
    # Hash the raw bytes so freshness tracks the file as written; a page saved
    # with invalid UTF-8 is still indexed rather than crashing the refresh.
    text = stale.raw.decode("utf-8", errors="replace")
    if is_specs:
        inputs = specs.index_inputs(text=text, stem=path.stem)
        page_input, chunks = inputs.page_input, inputs.chunk_inputs
    else:
        page_input = field.truncate_utf8(text=text, limit=field.PAGE_LIMIT)
        chunks = field.chunk_inputs(text) if _over_page_limit(stale.raw) else []
    return _PendingPage(
        filename=path.name,
        frontmatter=json.dumps(field.parse_text(path=path, text=text).meta),
        last_modified=stale.last_modified,
        sha256_hash=stale.sha256_hash,
        page_input=page_input,
        chunk_inputs=chunks,
    )


def _delete_rows(conn: sqlite3.Connection, filenames: list[str]) -> None:
    conn.executemany("DELETE FROM pages WHERE filename = ?", [(name,) for name in filenames])
    conn.executemany("DELETE FROM chunks WHERE filename = ?", [(name,) for name in filenames])


@dataclasses.dataclass(frozen=True)
class _Refreshed:
    """What a refresh changed, and the bytes of every page it read."""

    counts: Refresh
    raw: dict[str, bytes]


def _refresh(conn: sqlite3.Connection, field_dir: Path, embedder: Embedder) -> _Refreshed:
    is_specs = _is_specs(field_dir)
    # An outdated index is wiped only after embedding.
    plan = _plan_refresh(conn=conn, field_dir=field_dir)
    pending = [_pending_page(stale=stale, is_specs=is_specs) for stale in plan.stale]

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

    if plan.outdated:
        conn.execute("DELETE FROM pages")
        conn.execute("DELETE FROM chunks")
        conn.execute(f"PRAGMA user_version = {int(_rule_version(field_dir))}")
    # A pending page's `pages` row is replaced by the insert below, so deleting it here
    # matters only for its old chunks, which a page that shrank would otherwise keep.
    _delete_rows(conn=conn, filenames=[*plan.gone, *(page.filename for page in pending)])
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
    added = sum(1 for page in pending if page.filename not in plan.indexed.pages)
    counts = Refresh(
        added=added,
        updated=len(pending) - added,
        removed=len(plan.gone),
        unchanged=plan.unchanged,
    )
    return _Refreshed(counts=counts, raw=plan.raw)


def refresh(field_dir: Path, embedder: Embedder) -> Refresh:
    """Bring one field's index up to date with the pages beside it."""
    if not field_dir.is_dir():
        return Refresh(added=0, updated=0, removed=0, unchanged=0)
    conn = _open(index_path(field_dir, embedder))
    try:
        return _refresh(conn, field_dir, embedder).counts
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
    """Return the pages that stand out as nearest to `query`, best first, refreshing the index first.

    See `apply_cutoffs` for which pages count as hits and how they are ordered. `cutoffs`
    defaults to the measured ones for `field_dir`.
    """
    cutoffs = cutoffs or default_cutoffs(field_dir)
    ranking = rank_pages(
        field_dir,
        embedder,
        query,
        tokenizer=cutoffs.words.tokenizer if cutoffs.words.enabled else None,
    )
    hits = []
    for admitted in apply_cutoffs(ranking, cutoffs, limit=limit, exclude=exclude):
        page = admitted.page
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
                matched_by=admitted.matched_by,
            )
        )
    return hits


def _sources(field_dir: Path, raw: dict[str, bytes]) -> list[keywords.Source]:
    """Build the text the exact-word match searches: each page's title and body, never its frontmatter."""
    is_specs = _is_specs(field_dir)
    sources: list[keywords.Source] = []
    for filename, content in raw.items():
        text = content.decode("utf-8", errors="replace")
        path = field_dir / filename
        if is_specs:
            title, body = specs.searchable_text(text, stem=path.stem)
        else:
            page = field.parse_text(path=path, text=text)
            title, body = page.title, page.body
        sources.append(keywords.Source(filename=filename, title=title, body=body))
    return sources


def rank_pages(
    field_dir: Path, embedder: Embedder, query: str, *, tokenizer: str | None = None
) -> list[Ranked]:
    """Return every page of a field with its distance to `query`, nearest first, refreshing the index first.

    A page's distance is the nearest of its page vector and its chunk vectors, so a long
    page is found by any one section. A chunk counts only while its hash equals its page's
    hash, so chunks outlived by a `pages` row another tool rewrote never rank a page.

    No cutoff applies, so `apply_cutoffs` can measure the field's median against every page.
    With a `tokenizer`, each page that holds a word of the query also carries its word match.
    Without one, no keyword table is built and every page's `words` is None.
    """
    if not field_dir.is_dir():
        return []
    conn = _open(index_path(field_dir, embedder))
    try:
        refreshed = _refresh(conn, field_dir, embedder)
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
    matches = (
        keywords.match_words(_sources(field_dir, refreshed.raw), query, tokenizer=tokenizer)
        if tokenizer is not None
        else {}
    )
    return [
        Ranked(
            filename=row["filename"],
            frontmatter=row["frontmatter"],
            distance=float(row["distance"]),
            words=matches.get(row["filename"]),
        )
        for row in rows
    ]


def apply_cutoffs(
    ranking: list[Ranked],
    cutoffs: Cutoffs,
    *,
    limit: int,
    exclude: Callable[[dict[str, Any]], bool] | None = None,
) -> list[Admitted]:
    """Return the pages of a full ranking that count as hits, best first.

    A page is admitted by meaning when it stands out by the margin or by the drop (see the
    module constants), within `max_distance`. A cutoff rather than a bare top-k, so a query
    nothing answers returns nothing instead of the nearest pages dressed up as hits. A
    `min_margin` of 0 admits every page within `max_distance`. `exclude` drops a page by its
    frontmatter after the median is measured and before the drop is, so a dropped page never
    uses up `limit` and never decides where the break falls.

    A page is admitted by words when `cutoffs.words` has a rule and the page's word match
    passes it. With the rule off, the result is the meaning hits in distance order. Under
    `Combination.UNION` both sets are returned, ordered by reciprocal rank fusion of the
    vector rank and the word rank. Under `Combination.FALLBACK`, the meaning hits keep
    distance order, and the word hits are returned only when no page is admitted by meaning.

    Args:
        ranking (list[Ranked]): Every page of the field, as `rank_pages` returns it.
        cutoffs (Cutoffs): The rule, usually `default_cutoffs` for the directory ranked.
        limit (int): The most hits to return.
        exclude (Callable[[dict[str, Any]], bool] | None): Drops a page by its frontmatter,
            whichever rule admitted it.

    Returns:
        list[Admitted]: At most `limit` hits, each with the rules that admitted it.
    """
    by_meaning = _admitted_by_meaning(ranking, cutoffs, exclude)
    by_words = _admitted_by_words(ranking, cutoffs.words, exclude) if cutoffs.words.enabled else []
    meaning_names = {page.filename for page in by_meaning}
    word_names = {page.filename for page in by_words}

    def tagged(page: Ranked) -> Admitted:
        matched_by: tuple[MatchedBy, ...] = tuple(
            rule
            for rule, names in (("meaning", meaning_names), ("words", word_names))
            if page.filename in names
        )
        return Admitted(page=page, matched_by=matched_by)

    # Fusion would reorder meaning hits by any word ranks the ranking carries, so it runs
    # only when words are on.
    if not cutoffs.words.enabled or (
        cutoffs.words.combination is keywords.Combination.FALLBACK and by_meaning
    ):
        return [tagged(page) for page in by_meaning[:limit]]

    vector_ranks = {page.filename: rank for rank, page in enumerate(ranking, start=1)}
    candidates = {page.filename: page for page in (*by_meaning, *by_words)}.values()
    ordered = sorted(
        candidates,
        key=lambda page: (-_fused_score(vector_ranks[page.filename], page.words), page.filename),
    )
    return [tagged(page) for page in ordered[:limit]]


def _admitted_by_meaning(
    ranking: list[Ranked],
    cutoffs: Cutoffs,
    exclude: Callable[[dict[str, Any]], bool] | None,
) -> list[Ranked]:
    """Return every page the vector rule admits, nearest first, with no limit."""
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
    return [page for _index, page in admitted]


def _admitted_by_words(
    ranking: list[Ranked],
    word_cutoffs: keywords.WordCutoffs,
    exclude: Callable[[dict[str, Any]], bool] | None,
) -> list[Ranked]:
    """Return the visible pages whose word match passes the rule, in ranking order."""
    # The median is measured over every matching page, before `exclude` drops any.
    matched = [(page, page.words) for page in ranking if page.words is not None]
    if not matched:
        return []
    median_score = statistics.median(words.bm25_score for _page, words in matched)
    return [
        page
        for page, words in matched
        if (exclude is None or not exclude(page.meta))
        and keywords.admits(words, word_cutoffs, median_score=median_score)
    ]


def _fused_score(vector_rank: int, words: keywords.WordMatch | None) -> float:
    """Combine a page's vector rank and word rank into one score, higher being better.

    Reciprocal rank fusion needs no common scale for distances and BM25 scores. A page
    ranked first in either list receives a bonus, so a clear winner of one signal is not
    outvoted by a page that is merely middling in both.
    """
    score = 1 / (_FUSION_CONSTANT + vector_rank)
    # Any word match adds to the score, admitted by the word rule or not, so a meaning hit
    # that also matches words is ordered by both.
    first = vector_rank == 1
    if words is not None:
        score += 1 / (_FUSION_CONSTANT + words.bm25_rank)
        first = first or words.bm25_rank == 1
    return score + _FIRST_RANK_BONUS if first else score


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
