"""Tests for one field's vector index."""

from __future__ import annotations

import dataclasses
import itertools
import json
import sqlite3
import uuid
from typing import TYPE_CHECKING

import pytest

from sessionmemory.lib import field, fieldindex, keywords, specs
from sessionmemory.lib.embed import StubEmbedder

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path
    from typing import Any

NOW = "2026-09-01T14:03:11Z"

# Admits every page, for tests about what a search returns rather than which pages are hits.
_ADMIT_ALL = fieldindex.Cutoffs(max_distance=2.0, min_margin=0.0, min_drop=1.0, drop_window=5)


@pytest.fixture(autouse=True)
def _fixed_uuids(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin page uuids, since the stub embeds the whole file and a random uuid makes every distance random."""
    counter = itertools.count()
    monkeypatch.setattr(field.uuid, "uuid4", lambda: uuid.UUID(int=next(counter)))


def _page(directory: Path, title: str, body: str = "", summary: str = "s") -> Path:
    return field.new_page(directory, title=title, summary=summary, body=body, now=NOW)


def test_index_path_is_named_for_the_model_code(tmp_path):
    """Verify the index filename begins with the embedder's model code, as the spec requires."""
    assert fieldindex.index_path(tmp_path, StubEmbedder()) == tmp_path / "stub.sqlite3"


def test_refresh_on_missing_field_creates_nothing(tmp_path):
    """Verify a field that does not exist is not created by a read."""
    result = fieldindex.refresh(tmp_path / "absent", StubEmbedder())

    assert result == fieldindex.Refresh(added=0, updated=0, removed=0, unchanged=0)
    assert not (tmp_path / "absent").exists()


def test_refresh_adds_every_page_with_the_spec_columns(tmp_path):
    """Verify each page gets one row holding filename, frontmatter JSON, mtime, sha256, and a vector."""
    # Given two pages
    _page(tmp_path, "Alpha", body="one")
    _page(tmp_path, "Beta", body="two")

    # When refreshing
    result = fieldindex.refresh(tmp_path, StubEmbedder())

    # Then both are rows with the spec's columns
    assert result.added == 2
    conn = sqlite3.connect(fieldindex.index_path(tmp_path, StubEmbedder()))
    rows = conn.execute(
        "SELECT filename, frontmatter, last_modified, sha256_hash, embedding FROM pages ORDER BY filename"
    ).fetchall()
    conn.close()
    assert [row[0] for row in rows] == ["alpha.md", "beta.md"]
    assert json.loads(rows[0][1])["title"] == "Alpha"
    assert rows[0][2].endswith("Z")
    assert len(rows[0][3]) == 32
    assert len(rows[0][4]) == 4 * StubEmbedder().dim


def test_refresh_reembeds_only_what_changed(tmp_path):
    """Verify an unchanged page is skipped, an edited one is updated, a deleted one is removed."""
    # Given an indexed field
    alpha = _page(tmp_path, "Alpha", body="one")
    beta = _page(tmp_path, "Beta", body="two")
    fieldindex.refresh(tmp_path, StubEmbedder())

    # When one page changes and one disappears
    page = field.read_page(alpha)
    field.write_page(alpha, page.meta, "one, edited")
    beta.unlink()

    # Then the refresh reports exactly that
    result = fieldindex.refresh(tmp_path, StubEmbedder())
    assert result == fieldindex.Refresh(added=0, updated=1, removed=1, unchanged=0)


def test_refresh_ignores_the_index_file_and_debris(tmp_path):
    """Verify the sqlite file beside the pages is never treated as a page."""
    _page(tmp_path, "Alpha")
    fieldindex.refresh(tmp_path, StubEmbedder())
    (tmp_path / ".DS_Store").write_text("")

    result = fieldindex.refresh(tmp_path, StubEmbedder())

    assert result.unchanged == 1
    assert result.added == 0


def test_search_returns_nearest_first_with_title_and_summary(tmp_path):
    """Verify a search over a fresh field ranks by cosine distance and carries display fields."""
    # Given pages, one of which the stub embeds identically to the query text
    _page(tmp_path, "Match", summary="the match", body="")
    _page(tmp_path, "Other", summary="other", body="")
    matching_text = (tmp_path / "match.md").read_text(encoding="utf-8")

    # When searching with that exact text
    hits = fieldindex.search(tmp_path, StubEmbedder(), matching_text, limit=5, cutoffs=_ADMIT_ALL)

    # Then it is first, with its display fields, and the distance is bounded
    assert [hit.path.name for hit in hits] == ["match.md", "other.md"]
    assert hits[0].title == "Match"
    assert hits[0].summary == "the match"
    assert 0.0 <= hits[0].distance <= 2.0


def test_search_refreshes_before_querying(tmp_path):
    """Verify a page written moments ago is found without an explicit reindex."""
    _page(tmp_path, "Fresh")

    hits = fieldindex.search(tmp_path, StubEmbedder(), "anything", limit=5, cutoffs=_ADMIT_ALL)

    assert [hit.path.name for hit in hits] == ["fresh.md"]


def test_search_missing_field_is_empty(tmp_path):
    """Verify searching a project with no field yet returns nothing and creates nothing."""
    assert fieldindex.search(tmp_path / "absent", StubEmbedder(), "q", limit=5) == []
    assert not (tmp_path / "absent").exists()


def test_search_honors_limit(tmp_path):
    """Verify no more than limit hits come back."""
    for name in ("a", "b", "c"):
        _page(tmp_path, name)

    assert len(fieldindex.search(tmp_path, StubEmbedder(), "q", limit=2, cutoffs=_ADMIT_ALL)) == 2


def test_forget_removes_one_row(tmp_path):
    """Verify a deleted page's row can be dropped eagerly."""
    _page(tmp_path, "Alpha")
    fieldindex.refresh(tmp_path, StubEmbedder())

    fieldindex.forget(tmp_path, StubEmbedder(), "alpha.md")

    conn = sqlite3.connect(fieldindex.index_path(tmp_path, StubEmbedder()))
    assert conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0] == 0
    conn.close()


def test_forget_without_an_index_is_a_noop(tmp_path):
    """Verify forgetting from a field that was never indexed creates no index."""
    fieldindex.forget(tmp_path, StubEmbedder(), "alpha.md")
    assert not fieldindex.index_path(tmp_path, StubEmbedder()).exists()


def test_refresh_indexes_a_page_with_invalid_utf8_bytes(tmp_path):
    """Verify a page saved with invalid UTF-8 is indexed rather than crashing the refresh."""
    page = tmp_path / "invalid.md"
    page.write_bytes(b"---\ntitle: broken\nsummary: s\n---\n\xff\xfebody\n")

    result = fieldindex.refresh(tmp_path, StubEmbedder())

    assert result.added == 1
    hits = fieldindex.search(tmp_path, StubEmbedder(), "broken", limit=5, cutoffs=_ADMIT_ALL)
    assert [hit.path.name for hit in hits] == ["invalid.md"]


def test_a_corrupt_index_is_rebuilt(tmp_path):
    """Verify a file that is not a database is discarded and rebuilt rather than crashing a read."""
    _page(tmp_path, "Alpha")
    fieldindex.index_path(tmp_path, StubEmbedder()).write_bytes(b"not a database")

    hits = fieldindex.search(tmp_path, StubEmbedder(), "q", limit=5, cutoffs=_ADMIT_ALL)

    assert [hit.path.name for hit in hits] == ["alpha.md"]


def test_search_drops_hits_farther_than_max_distance(tmp_path):
    """Verify a page beyond the cutoff is not a hit, however few hits there are."""
    # Given a page the stub embeds identically to the query and one it does not
    _page(tmp_path, "Match", summary="the match", body="")
    _page(tmp_path, "Other", summary="other", body="")
    matching_text = (tmp_path / "match.md").read_text(encoding="utf-8")

    # When searching with a cutoff that only the identical page can clear
    hits = fieldindex.search(
        tmp_path,
        StubEmbedder(),
        matching_text,
        limit=5,
        cutoffs=dataclasses.replace(fieldindex.FIELD_CUTOFFS, max_distance=0.5),
    )

    # Then the far page is absent rather than padding the result
    assert [hit.path.name for hit in hits] == ["match.md"]


def test_search_default_cutoff_is_the_measured_one(tmp_path):
    """Verify a search with no cutoff named applies the measured default."""
    _page(tmp_path, "Far")

    assert fieldindex.search(tmp_path, StubEmbedder(), "unrelated", limit=5) == []


def _spec(directory: Path, name: str, text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(text, encoding="utf-8")
    return path


def test_refresh_embeds_a_spec_by_its_derived_input(tmp_path, monkeypatch):
    """Verify a spec's page vector embeds specs.embedding_input rather than the whole file."""
    directory = tmp_path / "specs"
    _spec(directory, "2026-10-03-pricing.md", "# Pricing\n\n## Problem\n\nSECRET-BODY\n")
    seen: list[str] = []
    embedder = StubEmbedder()
    original = embedder.encode_documents
    monkeypatch.setattr(
        embedder, "encode_documents", lambda texts: seen.extend(texts) or original(texts)
    )
    fieldindex.refresh(directory, embedder)
    assert "Pricing\n\nProblem" in seen


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("specs", fieldindex.SPECS_CUTOFFS),
        ("learnings", fieldindex.FIELD_CUTOFFS),
        ("logs", fieldindex.FIELD_CUTOFFS),
    ],
)
def test_default_cutoffs_follow_the_directory(tmp_path, name, expected):
    """Verify specs take their own measured cutoffs and the fields share theirs."""
    assert fieldindex.default_cutoffs(tmp_path / name) == expected


def test_search_in_specs_shows_the_derived_summary_and_status(tmp_path):
    """Verify a spec hit carries the hit summary and its status."""
    directory = tmp_path / "specs"
    _spec(directory, "a.md", "---\ntitle: A\nstatus: shipped\n---\n# A\n\n## Goal\n\nThe goal.\n")
    hits = fieldindex.search(directory, StubEmbedder(), "A", limit=5, cutoffs=_ADMIT_ALL)
    assert (hits[0].summary, hits[0].status) == ("The goal.", "shipped")


def test_search_exclude_does_not_use_up_the_limit(tmp_path):
    """Verify a retired nearest spec is skipped and the next current one still returns."""
    directory = tmp_path / "specs"
    for name, status in (("a.md", "superseded"), ("b.md", "draft"), ("c.md", "abandoned")):
        _spec(directory, name, f"---\ntitle: {name}\nstatus: {status}\n---\n# {name}\n")
    hits = fieldindex.search(
        directory,
        StubEmbedder(),
        "x",
        limit=1,
        cutoffs=_ADMIT_ALL,
        exclude=specs.is_retired,
    )
    assert [h.path.name for h in hits] == ["b.md"]


def test_refresh_indexes_a_spec_with_unparsable_frontmatter(tmp_path):
    """Verify a broken frontmatter block does not keep a spec out of the index."""
    directory = tmp_path / "specs"
    _spec(directory, "broken.md", "---\ntitle: [oops\n---\n# Broken\n")
    assert fieldindex.refresh(directory, StubEmbedder()).added == 1


def test_learning_hits_keep_their_frontmatter_summary(tmp_path):
    """Verify fields outside specs are unchanged: summary from frontmatter, status empty."""
    directory = tmp_path / "learnings"
    directory.mkdir()
    _page(directory, "T", summary="from meta")
    hits = fieldindex.search(directory, StubEmbedder(), "T", limit=1, cutoffs=_ADMIT_ALL)
    assert (hits[0].summary, hits[0].status) == ("from meta", "")


def test_search_in_specs_titles_a_hit_from_its_h1(tmp_path):
    """Verify a spec without a frontmatter title shows its first heading."""
    directory = tmp_path / "specs"
    _spec(directory, "a.md", "# The Heading\n\n## Goal\n\nText.\n")
    hits = fieldindex.search(directory, StubEmbedder(), "x", limit=5, cutoffs=_ADMIT_ALL)
    assert hits[0].title == "The Heading"


def test_search_skips_a_spec_whose_file_cannot_be_read(tmp_path):
    """Verify a spec deleted between the query and its hit read is skipped and the other hit returns."""
    directory = tmp_path / "specs"
    gone = _spec(directory, "a.md", "# A\n")
    _spec(directory, "b.md", "# B\n")

    def delete_a(_meta: dict) -> bool:
        # `exclude` runs for each row before its file is read, after the refresh.
        gone.unlink(missing_ok=True)
        return False

    hits = fieldindex.search(
        directory, StubEmbedder(), "x", limit=5, cutoffs=_ADMIT_ALL, exclude=delete_a
    )
    assert [h.path.name for h in hits] == ["b.md"]


def _user_version(index: Path) -> int:
    conn = sqlite3.connect(index)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _set_user_version(index: Path, version: int) -> None:
    conn = sqlite3.connect(index)
    try:
        conn.execute(f"PRAGMA user_version = {version}")
        conn.commit()
    finally:
        conn.close()


def test_refresh_stamps_a_specs_index_with_the_input_version(tmp_path):
    """Verify a new specs index records the version of the input rule that filled it."""
    directory = tmp_path / "specs"
    _spec(directory, "a.md", "# A\n")
    embedder = StubEmbedder()

    fieldindex.refresh(directory, embedder)

    assert _user_version(fieldindex.index_path(directory, embedder)) == specs.INDEX_VERSION


@pytest.mark.parametrize(
    "stamp",
    [
        pytest.param(specs.INDEX_VERSION + 1, id="newer"),
        pytest.param(specs.INDEX_VERSION - 1, id="previous-chunk-rule"),
        pytest.param(specs.INDEX_VERSION - 100, id="previous-input-version"),
        pytest.param(2, id="input-version-2-before-chunks"),
    ],
)
def test_refresh_reembeds_every_spec_when_the_index_version_differs(tmp_path, stamp):
    """Verify a specs index stamped with another index version is cleared and re-embedded."""
    directory = tmp_path / "specs"
    _spec(directory, "a.md", "# A\n")
    _spec(directory, "b.md", "# B\n")
    embedder = StubEmbedder()
    fieldindex.refresh(directory, embedder)
    index = fieldindex.index_path(directory, embedder)
    _set_user_version(index, stamp)

    result = fieldindex.refresh(directory, embedder)

    assert (result.added, result.unchanged) == (2, 0)
    assert _user_version(index) == specs.INDEX_VERSION
    assert fieldindex.refresh(directory, embedder).unchanged == 2


def test_refresh_stamps_a_field_index_with_the_chunk_rule_version(tmp_path):
    """Verify a field's index records the chunk rule that filled it and then reads as fresh."""
    directory = tmp_path / "learnings"
    directory.mkdir()
    _page(directory, "T")
    embedder = StubEmbedder()
    fieldindex.refresh(directory, embedder)
    index = fieldindex.index_path(directory, embedder)

    result = fieldindex.refresh(directory, embedder)

    assert _user_version(index) == field.CHUNK_RULE_VERSION
    assert (result.added, result.unchanged) == (0, 1)


def test_refresh_reembeds_every_page_when_the_chunk_rule_version_differs(tmp_path):
    """Verify an index stamped with another chunk rule is cleared and every page re-embedded."""
    directory = tmp_path / "learnings"
    directory.mkdir()
    _long_page(directory, "Long")
    _page(directory, "Short")
    embedder = StubEmbedder()
    fieldindex.refresh(directory, embedder)
    index = fieldindex.index_path(directory, embedder)
    _set_user_version(index, field.CHUNK_RULE_VERSION + 1)

    result = fieldindex.refresh(directory, embedder)

    assert (result.added, result.unchanged) == (2, 0)
    assert _user_version(index) == field.CHUNK_RULE_VERSION
    assert [ordinal for _name, ordinal in _chunk_rows(index)] == [0, 1, 2, 3]


def _long_body(sections: int) -> str:
    return "".join(f"## H{n}\n\n{'x' * 3000}\n\n" for n in range(sections))


def _long_page(directory: Path, title: str, sections: int = 8) -> Path:
    return _page(directory, title, body=_long_body(sections))


def _chunk_rows(index: Path) -> list[tuple[str, int]]:
    conn = sqlite3.connect(index)
    try:
        return [
            (row[0], row[1])
            for row in conn.execute(
                "SELECT filename, ordinal FROM chunks ORDER BY filename, ordinal"
            )
        ]
    finally:
        conn.close()


def _hashes(index: Path, table: str) -> set[bytes]:
    conn = sqlite3.connect(index)
    try:
        return {row[0] for row in conn.execute(f"SELECT sha256_hash FROM {table}")}  # noqa: S608
    finally:
        conn.close()


def test_refresh_stores_chunks_only_for_a_long_page(tmp_path):
    """Verify a long page gets chunks carrying its hash and a short page gets none."""
    _long_page(tmp_path, "Long")
    _page(tmp_path, "Short")
    embedder = StubEmbedder()

    fieldindex.refresh(tmp_path, embedder)

    index = fieldindex.index_path(tmp_path, embedder)
    assert _chunk_rows(index) == [("long.md", n) for n in range(4)]
    conn = sqlite3.connect(index)
    try:
        page_hash = conn.execute(
            "SELECT sha256_hash FROM pages WHERE filename = 'long.md'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert _hashes(index, "chunks") == {page_hash}


def test_refresh_chunks_a_short_spec(tmp_path):
    """Verify a spec within the page limit gets body chunks that rank it."""
    directory = tmp_path / "specs"
    text = "---\ntitle: A\n---\n# A\n\n## Goal\n\n" + "Reconcile invoices nightly. " * 5
    assert len(text.encode()) < 300
    _spec(directory, "a.md", text)
    _spec(directory, "b.md", "# B\n\n## Goal\n\nSomething else entirely.\n")
    embedder = StubEmbedder()
    query = specs.chunk_inputs(text, stem="a")[0]

    ranking = fieldindex.rank_pages(directory, embedder, query)

    assert ("a.md", 0) in _chunk_rows(fieldindex.index_path(directory, embedder))
    assert ranking[0].filename == "a.md"
    assert ranking[0].distance == pytest.approx(0.0, abs=1e-6)


@pytest.mark.parametrize(
    ("directory_name", "filename", "text"),
    [
        ("specs", "a.md", "---\ntitle: A\nstatus: draft\n---\n"),
        ("learnings", "a.md", f"---\ntitle: A\nsummary: {'s' * 9000}\n---\n\n   \n"),
    ],
    ids=["frontmatter-only-spec", "long-field-page-with-blank-body"],
)
def test_refresh_leaves_a_page_with_a_blank_body_unchanged(
    tmp_path, directory_name, filename, text
):
    """Verify a page whose body yields no chunks reads as fresh on the next refresh."""
    directory = tmp_path / directory_name
    _spec(directory, filename, text)
    embedder = StubEmbedder()
    fieldindex.refresh(directory, embedder)

    result = fieldindex.refresh(directory, embedder)

    assert _chunk_rows(fieldindex.index_path(directory, embedder)) == []
    assert (result.updated, result.unchanged) == (0, 1)


def test_search_hides_a_superseded_spec_found_by_a_chunk(tmp_path):
    """Verify a retired spec matched only through a chunk stays hidden unless asked for."""
    directory = tmp_path / "specs"
    text = "---\ntitle: Old\nstatus: superseded\n---\n# Old\n\n## Goal\n\nRetry webhooks.\n"
    _spec(directory, "old.md", text)
    _spec(directory, "new.md", "# New\n\n## Goal\n\nSomething else.\n")
    query = specs.chunk_inputs(text, stem="old")[0]

    def names(exclude: Callable[[dict[str, Any]], bool] | None) -> list[str]:
        hits = fieldindex.search(
            directory, StubEmbedder(), query, limit=5, cutoffs=_ADMIT_ALL, exclude=exclude
        )
        return [hit.path.name for hit in hits]

    assert "old.md" not in names(specs.is_retired)
    assert "old.md" in names(None)


def test_refresh_stores_no_chunks_for_a_short_page_with_invalid_utf8(tmp_path):
    """Verify the page limit is measured on the file's bytes, not on its decoded text."""
    # Each invalid byte decodes to a 3-byte replacement character, so the text passes the
    # limit while the file stays within it.
    raw = b"---\ntitle: t\nsummary: s\n---\n" + b"\xff" * 4000
    assert len(raw) <= field.PAGE_LIMIT
    (tmp_path / "invalid.md").write_bytes(raw)
    embedder = StubEmbedder()

    fieldindex.refresh(tmp_path, embedder)

    assert _chunk_rows(fieldindex.index_path(tmp_path, embedder)) == []


class _WriterCheckingEmbedder(StubEmbedder):
    """Asserts, while embedding, that another connection can still write the index."""

    def __init__(self, index: Path) -> None:
        super().__init__()
        self.index = index

    def encode_documents(self, texts: Sequence[str]) -> list[list[float]]:
        other = sqlite3.connect(self.index, isolation_level=None)
        try:
            other.execute("PRAGMA busy_timeout = 0")
            other.execute("BEGIN IMMEDIATE")
            other.execute("ROLLBACK")
        finally:
            other.close()
        return super().encode_documents(texts)


@pytest.mark.parametrize("outdated", [False, True], ids=["current-rule", "outdated-rule"])
def test_refresh_holds_no_write_lock_while_embedding(tmp_path, outdated):
    """Verify a concurrent refresh is not locked out for as long as the model takes."""
    path = _long_page(tmp_path, "Long")
    _page(tmp_path, "Gone")
    fieldindex.refresh(tmp_path, StubEmbedder())
    field.write_page(path, field.read_page(path).meta, _long_body(5))
    (tmp_path / "gone.md").unlink()
    index = fieldindex.index_path(tmp_path, StubEmbedder())
    if outdated:
        _set_user_version(index, field.CHUNK_RULE_VERSION + 1)

    fieldindex.refresh(tmp_path, _WriterCheckingEmbedder(index))

    assert _hashes(index, "chunks") == _hashes(index, "pages")
    assert {name for name, _ordinal in _chunk_rows(index)} == {"long.md"}


def test_refresh_replaces_chunks_when_a_long_page_changes(tmp_path):
    """Verify a rewritten long page ends with chunks for its new content only."""
    path = _long_page(tmp_path, "Long")
    embedder = StubEmbedder()
    fieldindex.refresh(tmp_path, embedder)
    field.write_page(path, field.read_page(path).meta, _long_body(5))

    fieldindex.refresh(tmp_path, embedder)

    index = fieldindex.index_path(tmp_path, embedder)
    assert _chunk_rows(index) == [("long.md", n) for n in range(3)]
    assert _hashes(index, "chunks") == _hashes(index, "pages")


def test_refresh_rebuilds_chunks_that_lack_the_page_hash(tmp_path):
    """Verify an unchanged long page whose chunks another writer left behind is re-chunked."""
    _long_page(tmp_path, "Long")
    embedder = StubEmbedder()
    fieldindex.refresh(tmp_path, embedder)
    index = fieldindex.index_path(tmp_path, embedder)
    conn = sqlite3.connect(index)
    try:
        conn.execute("UPDATE chunks SET sha256_hash = ?", (bytes(32),))
        conn.commit()
    finally:
        conn.close()

    result = fieldindex.refresh(tmp_path, embedder)

    assert (result.updated, result.unchanged) == (1, 0)
    assert _chunk_rows(index) == [("long.md", n) for n in range(4)]
    assert _hashes(index, "chunks") == _hashes(index, "pages")


def test_refresh_drops_chunks_when_a_page_shrinks_or_goes(tmp_path):
    """Verify chunks leave with a page that became short or was deleted."""
    shrinking = _long_page(tmp_path, "Shrinking")
    deleted = _long_page(tmp_path, "Deleted")
    embedder = StubEmbedder()
    fieldindex.refresh(tmp_path, embedder)
    field.write_page(shrinking, field.read_page(shrinking).meta, "x" * 100)
    deleted.unlink()

    fieldindex.refresh(tmp_path, embedder)

    assert _chunk_rows(fieldindex.index_path(tmp_path, embedder)) == []


def test_forget_removes_a_pages_chunks(tmp_path):
    """Verify forgetting a page removes its chunks with its row."""
    _long_page(tmp_path, "Long")
    embedder = StubEmbedder()
    fieldindex.refresh(tmp_path, embedder)

    fieldindex.forget(tmp_path, embedder, "long.md")

    assert _chunk_rows(fieldindex.index_path(tmp_path, embedder)) == []


def test_refresh_indexes_a_long_page_with_unparsable_frontmatter(tmp_path):
    """Verify a long page whose frontmatter cannot be parsed is still chunked."""
    (tmp_path / "broken.md").write_text("---\ntitle: [\n---\n" + "x\n\n" * 5000, encoding="utf-8")
    embedder = StubEmbedder()

    result = fieldindex.refresh(tmp_path, embedder)

    assert result.added == 1
    assert len(_chunk_rows(fieldindex.index_path(tmp_path, embedder))) >= 2


def test_rank_pages_finds_a_long_page_by_its_last_chunk(tmp_path):
    """Verify a query matching only a late chunk ranks its long page first."""
    long_path = _long_page(tmp_path, "Long")
    for title in ("One", "Two", "Three"):
        _page(tmp_path, title)
    query = field.chunk_inputs(long_path.read_text(encoding="utf-8"))[-1]

    ranking = fieldindex.rank_pages(tmp_path, StubEmbedder(), query)

    assert len(ranking) == 4
    assert ranking[0].filename == "long.md"
    assert ranking[0].distance == pytest.approx(0.0, abs=1e-6)


def test_rank_pages_ignores_chunks_of_another_version_of_the_page(tmp_path, monkeypatch):
    """Verify chunks whose hash differs from the page row's hash do not rank the page."""
    long_path = _long_page(tmp_path, "Long")
    embedder = StubEmbedder()
    fieldindex.refresh(tmp_path, embedder)
    conn = sqlite3.connect(fieldindex.index_path(tmp_path, embedder))
    try:
        conn.execute("UPDATE pages SET sha256_hash = ?", (bytes(32),))
        conn.commit()
    finally:
        conn.close()
    monkeypatch.setattr(fieldindex, "_refresh", lambda *_args, **_kwargs: None)
    query = field.chunk_inputs(long_path.read_text(encoding="utf-8"))[-1]

    ranking = fieldindex.rank_pages(tmp_path, embedder, query)

    assert ranking[0].distance > 0.1


def _ranking(*distances: float) -> list[fieldindex.Ranked]:
    return [
        fieldindex.Ranked(filename=f"p{index}.md", frontmatter="{}", distance=distance)
        for index, distance in enumerate(distances)
    ]


_RULE = fieldindex.Cutoffs(max_distance=1.0, min_margin=0.17, min_drop=0.05, drop_window=5)
_MARGIN_ONLY = dataclasses.replace(_RULE, min_drop=1.0)
_DENSE = (0.30, 0.37, 0.375, 0.38, 0.385, 0.39, 0.395, 0.40)


@pytest.mark.parametrize(
    ("distances", "cutoffs", "expected"),
    [
        pytest.param(
            (0.20, 0.60, 0.61, 0.62, 0.63, 0.64, 0.65, 0.66, 0.67),
            _MARGIN_ONLY,
            ["p0.md"],
            id="margin-admits-a-page-far-below-the-median",
        ),
        pytest.param(
            _DENSE, _RULE, ["p0.md"], id="drop-admits-the-answer-in-a-dense-field-the-margin-misses"
        ),
        pytest.param(
            (0.30, 0.31, 0.40, 0.41, 0.42, 0.43, 0.44, 0.45),
            _RULE,
            ["p0.md", "p1.md"],
            id="drop-keeps-a-cluster-above-the-break",
        ),
        pytest.param(
            _DENSE,
            dataclasses.replace(_RULE, max_distance=0.25),
            [],
            id="max-distance-caps-the-drop",
        ),
        pytest.param(
            (0.30, 0.34, 0.375, 0.38, 0.385, 0.39, 0.395, 0.40),
            _RULE,
            [],
            id="a-drop-under-the-minimum-admits-nothing",
        ),
        pytest.param(
            (0.30, 0.31, 0.32, 0.33, 0.34, 0.50, 0.51, 0.52),
            _RULE,
            [],
            id="a-drop-past-the-window-admits-nothing",
        ),
        pytest.param(
            (0.20, 0.60),
            _MARGIN_ONLY,
            ["p0.md"],
            id="small-field-measures-the-margin-against-the-fallback",
        ),
        pytest.param(
            (0.90,),
            dataclasses.replace(_RULE, min_drop=0.0),
            [],
            id="a-single-far-page-has-no-drop",
        ),
        pytest.param(
            (0.50, 0.60, 0.70),
            dataclasses.replace(_MARGIN_ONLY, max_distance=0.65, min_margin=0.0),
            ["p0.md", "p1.md"],
            id="margin-zero-leaves-only-max-distance",
        ),
    ],
)
def test_apply_cutoffs_admits_pages_that_stand_out_by_margin_or_drop(distances, cutoffs, expected):
    """Verify which ranked pages count as hits under each part of the rule."""
    hits = fieldindex.apply_cutoffs(_ranking(*distances), cutoffs, limit=10)
    assert [admitted.page.filename for admitted in hits] == expected
    assert all(admitted.matched_by == ("meaning",) for admitted in hits)


def test_apply_cutoffs_measures_the_drop_over_pages_the_caller_can_see():
    """Verify a hidden page at the top neither makes the break nor hides the visible leader's."""
    # Given a superseded spec far ahead, then a current leader clear of a packed field
    retired = fieldindex.Ranked(
        filename="old.md", frontmatter=json.dumps({"status": "superseded"}), distance=0.10
    )
    ranking = [retired, *_ranking(0.30, 0.37, 0.375, 0.38, 0.385, 0.39, 0.395, 0.40)]

    # When retired specs are excluded
    hits = fieldindex.apply_cutoffs(ranking, _RULE, limit=10, exclude=specs.is_retired)

    # Then the current leader comes back on its own gap
    assert [admitted.page.filename for admitted in hits] == ["p0.md"]


_NO_VECTOR_HITS = fieldindex.Cutoffs(max_distance=-1.0, min_margin=1.0, min_drop=1.0, drop_window=5)
_WORDS_UNION = keywords.WordCutoffs(rule=keywords.WordRule.ALL_TERMS)
_WORDS_FALLBACK = dataclasses.replace(_WORDS_UNION, combination=keywords.Combination.FALLBACK)
_FAR_FIELD = (0.20, 0.60, 0.61, 0.62, 0.63, 0.64, 0.65, 0.66, 0.67)


def _match(*, rank: int = 1, all_terms: bool = True) -> keywords.WordMatch:
    return keywords.WordMatch(
        bm25_rank=rank,
        bm25_score=10.0 - rank,
        holds_all_terms=all_terms,
        rarest_term_pages=1,
        holds_identifier_term=True,
    )


def _with_words(
    ranking: list[fieldindex.Ranked], matches: dict[int, keywords.WordMatch]
) -> list[fieldindex.Ranked]:
    return [
        dataclasses.replace(page, words=matches.get(index)) for index, page in enumerate(ranking)
    ]


def _matched_by(hits: list[fieldindex.Admitted]) -> dict[str, tuple[str, ...]]:
    return {admitted.page.filename: admitted.matched_by for admitted in hits}


def test_apply_cutoffs_union_admits_both_rules():
    """Verify a page admitted by either rule is returned, tagged with each rule that admitted it."""
    # Given p0 admitted by meaning only, p5 by words only, and p1 failing both
    ranking = _with_words(_ranking(*_FAR_FIELD), {5: _match(rank=1)})
    cutoffs = dataclasses.replace(_MARGIN_ONLY, words=_WORDS_UNION)

    hits = fieldindex.apply_cutoffs(ranking, cutoffs, limit=10)

    assert _matched_by(hits) == {"p0.md": ("meaning",), "p5.md": ("words",)}


def test_apply_cutoffs_tags_a_page_admitted_by_both_rules():
    """Verify a page that passes the vector rule and the keyword rule carries both tags."""
    ranking = _with_words(_ranking(*_FAR_FIELD), {0: _match(rank=1)})
    cutoffs = dataclasses.replace(_MARGIN_ONLY, words=_WORDS_UNION)

    hits = fieldindex.apply_cutoffs(ranking, cutoffs, limit=10)

    assert _matched_by(hits) == {"p0.md": ("meaning", "words")}


def test_apply_cutoffs_fallback_uses_words_only_when_meaning_admits_nothing():
    """Verify the fallback combination returns word hits only when no page is admitted by meaning."""
    ranking = _with_words(_ranking(*_FAR_FIELD), {5: _match(rank=1)})

    with_meaning = fieldindex.apply_cutoffs(
        ranking, dataclasses.replace(_MARGIN_ONLY, words=_WORDS_FALLBACK), limit=10
    )
    without_meaning = fieldindex.apply_cutoffs(
        ranking, dataclasses.replace(_NO_VECTOR_HITS, words=_WORDS_FALLBACK), limit=10
    )

    assert _matched_by(with_meaning) == {"p0.md": ("meaning",)}
    assert _matched_by(without_meaning) == {"p5.md": ("words",)}


# Two pages within `max_distance` of the query, then eight far ones.
_TWO_NEAR = (0.10, 0.11, 0.50, 0.51, 0.52, 0.53, 0.54, 0.55, 0.56, 0.57)
_ADMIT_TWO_NEAR = fieldindex.Cutoffs(
    max_distance=0.2, min_margin=0.0, min_drop=1.0, drop_window=5, words=_WORDS_UNION
)


@pytest.mark.parametrize(
    ("matches", "expected"),
    [
        pytest.param(
            {8: _match(rank=1)},
            ["p8.md", "p0.md", "p1.md"],
            id="first-word-rank-outranks-the-nearest-vector-pages",
        ),
        pytest.param({}, ["p0.md", "p1.md"], id="pages-with-no-word-match-keep-vector-order"),
    ],
)
def test_apply_cutoffs_orders_union_hits_by_rank_fusion(matches, expected):
    """Verify the fused score decides the order of a union, and a missing word match leaves vector order."""
    ranking = _with_words(_ranking(*_TWO_NEAR), matches)

    hits = fieldindex.apply_cutoffs(ranking, _ADMIT_TWO_NEAR, limit=10)

    assert [admitted.page.filename for admitted in hits] == expected


def test_apply_cutoffs_limit_applies_after_ordering():
    """Verify the limit keeps the best fused scores of a union, not the first admitted."""
    ranking = _with_words(_ranking(*_TWO_NEAR), {8: _match(rank=1), 9: _match(rank=2)})

    hits = fieldindex.apply_cutoffs(ranking, _ADMIT_TWO_NEAR, limit=2)

    assert [admitted.page.filename for admitted in hits] == ["p8.md", "p0.md"]


def test_apply_cutoffs_hides_a_retired_spec_admitted_by_words():
    """Verify `exclude` hides a page the keyword rule admits, as it does for the vector rule."""
    retired = fieldindex.Ranked(
        filename="old.md",
        frontmatter=json.dumps({"status": "superseded"}),
        distance=0.9,
        words=_match(rank=1),
    )
    cutoffs = dataclasses.replace(_NO_VECTOR_HITS, words=_WORDS_UNION)

    hidden = fieldindex.apply_cutoffs([retired], cutoffs, limit=10, exclude=specs.is_retired)
    shown = fieldindex.apply_cutoffs([retired], cutoffs, limit=10, exclude=None)

    assert hidden == []
    assert _matched_by(shown) == {"old.md": ("words",)}


def _field_with(directory: Path, pages: dict[str, bytes]) -> None:
    directory.mkdir()
    for name, content in pages.items():
        (directory / name).write_bytes(content)


def _learning(body: str, *, extra_frontmatter: str = "") -> bytes:
    return (
        f"---\ntitle: T\nsummary: s\ncreated: {NOW}\nupdated: {NOW}\n{extra_frontmatter}---\n{body}\n"
    ).encode()


def test_rank_pages_attaches_word_matches(tmp_path):
    """Verify a page holding a query word carries its match, and no keyword work happens without a tokenizer."""
    _field_with(
        tmp_path / "learnings",
        {"a.md": _learning("the sweep.lock file"), "b.md": _learning("nothing relevant")},
    )
    embedder = StubEmbedder()

    matched = fieldindex.rank_pages(
        tmp_path / "learnings", embedder, "sweep.lock", tokenizer=keywords.TOKENIZERS[0]
    )
    unmatched = fieldindex.rank_pages(tmp_path / "learnings", embedder, "sweep.lock")

    assert {page.filename: page.words is not None for page in matched} == {
        "a.md": True,
        "b.md": False,
    }
    assert all(page.words is None for page in unmatched)


def test_rank_pages_does_not_match_frontmatter(tmp_path):
    """Verify a query naming only a frontmatter value matches no page."""
    _field_with(
        tmp_path / "learnings",
        {"a.md": _learning("plain body", extra_frontmatter="session_id: 7f3a9c\n")},
    )

    ranking = fieldindex.rank_pages(
        tmp_path / "learnings", StubEmbedder(), "7f3a9c", tokenizer=keywords.TOKENIZERS[0]
    )

    assert [page.words for page in ranking] == [None]


@pytest.mark.parametrize(
    ("query", "matches"),
    [
        pytest.param("sweep.lock", True, id="identifier-in-title"),
        pytest.param("retry.backoff", True, id="identifier-in-body"),
        pytest.param("7f3a9c", False, id="token-only-in-frontmatter"),
    ],
)
def test_rank_pages_matches_a_spec_by_title_and_body_not_frontmatter(tmp_path, query, matches):
    """Verify a spec's H1 title and body are searched for words, and its frontmatter is not."""
    directory = tmp_path / "specs"
    _field_with(
        directory,
        {
            "a.md": (
                b"---\nstatus: draft\nsession_id: 7f3a9c\n---\n"
                b"# The sweep.lock design\n\nUse retry.backoff between attempts.\n"
            )
        },
    )

    ranking = fieldindex.rank_pages(
        directory, StubEmbedder(), query, tokenizer=keywords.TOKENIZERS[0]
    )

    assert [page.words is not None for page in ranking] == [matches]


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(b"---\ntitle: T\n---\nzebrafish \xff\n", id="invalid-utf8"),
        pytest.param(b"---\ntitle: T\nzebrafish in an unclosed block\n", id="unclosed-frontmatter"),
    ],
)
def test_rank_pages_matches_a_page_with_invalid_utf8_or_broken_frontmatter(tmp_path, content):
    """Verify a page the parser cannot read cleanly is still matched on its body words."""
    _field_with(tmp_path / "learnings", {"a.md": content})

    ranking = fieldindex.rank_pages(
        tmp_path / "learnings", StubEmbedder(), "zebrafish", tokenizer=keywords.TOKENIZERS[0]
    )

    assert [page.words is not None for page in ranking] == [True]


def test_rank_pages_on_a_missing_field_is_empty(tmp_path):
    """Verify a missing directory ranks nothing even when a tokenizer is given."""
    assert (
        fieldindex.rank_pages(
            tmp_path / "absent", StubEmbedder(), "anything", tokenizer=keywords.TOKENIZERS[0]
        )
        == []
    )
