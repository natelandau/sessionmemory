"""Tests for the page model."""

from __future__ import annotations

import uuid

import pytest

from sessionmemory.lib import field
from sessionmemory.lib.frontmatter import parse
from sessionmemory.lib.ids import MAX_ID_LENGTH

NOW = "2026-09-01T14:03:11Z"
DAY = "2026-09-01"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("carbon-fiber.md", True),
        ("a.md", True),
        ("2026-09-01-session-3.md", True),
        ("Carbon.md", False),
        ("-leading.md", False),
        ("trailing-.md", False),
        ("under_score.md", False),
        ("notes.txt", False),
        (".md", False),
    ],
)
def test_is_page_name(name, expected):
    """Verify the spec's filename rule is applied exactly."""
    assert field.is_page_name(name) is expected


@pytest.mark.parametrize(
    "name", [".DS_Store", "desktop.ini", "Thumbs.db", "page.sync-conflict-20260901.md", "page.md~"]
)
def test_is_debris(name):
    """Verify sync and OS debris is recognized."""
    assert field.is_debris(name) is True


def test_iter_pages_returns_sorted_conformant_files_only(tmp_path):
    """Verify only conformant top-level .md files are pages, and in sorted order."""
    # Given a field with pages, debris, a nonconformant name, and a subdirectory
    (tmp_path / "beta.md").write_text("b")
    (tmp_path / "alpha.md").write_text("a")
    (tmp_path / "Bad Name.md").write_text("x")
    (tmp_path / ".DS_Store").write_text("")
    (tmp_path / "nested").mkdir()
    (tmp_path / "nested" / "deep.md").write_text("d")
    (tmp_path / "nomic-embed-text-v1.5.sqlite3").write_bytes(b"")

    # When listing pages
    names = [path.name for path in field.iter_pages(tmp_path)]

    # Then only the two pages appear, sorted
    assert names == ["alpha.md", "beta.md"]


def test_iter_pages_missing_directory_is_empty(tmp_path):
    """Verify a field that does not exist yet lists nothing rather than raising."""
    assert field.iter_pages(tmp_path / "absent") == []


def test_new_page_writes_the_five_fields_and_quoted_datetimes(tmp_path):
    """Verify a new page carries title, uuid, summary, created, updated, with datetimes quoted."""
    # When creating a page
    path = field.new_page(
        tmp_path, title="Carbon Fiber Woks", summary="Thermal notes", body="Prose.", now=NOW
    )

    # Then the file is named from the title and holds the five fields
    assert path.name == "carbon-fiber-woks.md"
    text = path.read_text(encoding="utf-8")
    meta, body = parse(text)
    assert list(meta) == ["title", "uuid", "summary", "created", "updated"]
    assert meta["title"] == "Carbon Fiber Woks"
    uuid.UUID(meta["uuid"])
    assert meta["created"] == NOW
    assert meta["updated"] == NOW
    assert body == "Prose.\n"
    assert f"created: '{NOW}'" in text


def test_new_page_collision_takes_a_numeric_suffix(tmp_path):
    """Verify two pages with one title land in different files inside the flat field."""
    first = field.new_page(tmp_path, title="Same", summary="s", body="", now=NOW)
    second = field.new_page(tmp_path, title="Same", summary="s", body="", now=NOW)

    assert first.name == "same.md"
    assert second.name == "same-2.md"


def test_new_page_refuses_a_title_with_no_slug(tmp_path):
    """Verify a title that slugifies to nothing raises rather than writing '.md'."""
    with pytest.raises(field.PageError):
        field.new_page(tmp_path, title="!!!", summary="s", body="", now=NOW)


def test_claim_filename_retries_a_candidate_lost_to_a_race(tmp_path, mocker):
    """Verify a claim lost to a concurrent writer retries the next candidate.

    `taken` is computed from the directory listing before the loop starts, so it never
    sees a name a competing writer claims after that snapshot; only `atomic.claim`
    returning False models that race.
    """
    real_claim = field.atomic.claim
    calls: list[object] = []

    def flaky_claim(path: object) -> bool:
        calls.append(path)
        return real_claim(path) if len(calls) > 1 else False

    mocker.patch("sessionmemory.lib.field.atomic.claim", side_effect=flaky_claim)

    path = field.claim_filename(tmp_path, "Same")

    assert path.name == "same-2.md"
    assert len(calls) == 2


def test_claim_filename_raises_when_no_name_is_free(tmp_path, mocker):
    """Verify exhausting every candidate raises rather than looping forever."""
    mocker.patch("sessionmemory.lib.field.atomic.claim", return_value=False)

    with pytest.raises(field.PageError, match="no free filename"):
        field.claim_filename(tmp_path, "Same")


def test_create_removes_the_claimed_file_when_writing_content_fails(tmp_path, mocker):
    """Verify a claimed but unwritten file is not left behind after a write failure."""
    mocker.patch("sessionmemory.lib.field.atomic.write_text", side_effect=OSError("disk full"))

    with pytest.raises(OSError, match="disk full"):
        field.new_page(tmp_path, title="T", summary="S", body="B", now=NOW)

    assert list(tmp_path.iterdir()) == []


def test_new_document_writes_title_and_dates_only(tmp_path):
    """Verify a spec or plan carries no uuid and no summary."""
    path = field.new_document(tmp_path, title="A Plan", body="Steps.", now=NOW, day=DAY)

    meta, _ = parse(path.read_text(encoding="utf-8"))
    assert list(meta) == ["title", "created", "updated"]


def test_new_document_with_status_appends_it_after_the_dates(tmp_path):
    """Verify a given status becomes the fourth key."""
    path = field.new_document(tmp_path, title="A Spec", body="", now=NOW, day=DAY, status="draft")

    meta, _ = parse(path.read_text(encoding="utf-8"))
    assert list(meta) == ["title", "created", "updated", "status"]


def test_new_document_names_the_file_for_its_creation_date(tmp_path):
    """Verify a spec or plan is filed under the day it was created."""
    path = field.new_document(tmp_path, title="A Plan", body="", now=NOW, day=DAY)

    assert path.name == "2026-09-01-a-plan.md"


def test_new_document_does_not_repeat_a_date_the_title_carries(tmp_path):
    """Verify a title that already names its creation date is not dated twice."""
    path = field.new_document(tmp_path, title="2026-09-01 A Plan", body="", now=NOW, day=DAY)

    assert path.name == "2026-09-01-a-plan.md"


def test_new_document_keeps_a_dated_name_within_the_id_limit(tmp_path):
    """Verify the date is paid for out of the slug's budget rather than added on top."""
    path = field.new_document(tmp_path, title="word " * 40, body="", now=NOW, day=DAY)

    assert len(path.stem) <= MAX_ID_LENGTH
    assert path.name.startswith("2026-09-01-word")


def test_new_document_names_the_file_for_the_day_given_not_the_timestamp(tmp_path):
    """Verify the filename follows the caller's local day even when the UTC timestamp has rolled over."""
    path = field.new_document(
        tmp_path, title="A Plan", body="", now="2026-09-02T01:00:00Z", day="2026-09-01"
    )

    assert path.name == "2026-09-01-a-plan.md"


def test_read_page_exposes_fields_and_size(tmp_path):
    """Verify a page reads back with its fields and byte size."""
    path = field.new_page(tmp_path, title="T", summary="S", body="B", now=NOW)

    page = field.read_page(path)

    assert page.title == "T"
    assert page.summary == "S"
    assert page.body == "B\n"
    assert page.size == path.stat().st_size
    assert page.created == NOW
    assert page.updated == NOW


def test_read_page_without_frontmatter_is_still_a_page(tmp_path):
    """Verify the spec's rule that pages without frontmatter are valid."""
    path = tmp_path / "bare.md"
    path.write_text("Just prose.\n", encoding="utf-8")

    page = field.read_page(path)

    assert page.meta == {}
    assert page.title == ""
    assert page.body == "Just prose.\n"


def test_write_page_leaves_an_equivalent_file_untouched(tmp_path):
    """Verify a write that changes nothing does not touch the file's mtime."""
    path = field.new_page(tmp_path, title="T", summary="S", body="B", now=NOW)
    page = field.read_page(path)
    before = path.stat().st_mtime_ns

    field.write_page(path, page.meta, page.body)

    assert path.stat().st_mtime_ns == before


def _section(name: str, size: int) -> str:
    head = f"## {name}\n"
    return head + "a" * (size - len(head) - 1) + "\n"


_SECTIONS_BODY = "".join(_section(f"H{i}", 3000) for i in range(8))
_SECTIONS_TEXT = f"---\ntitle: T\nsummary: S\n---\n{_SECTIONS_BODY}"
_PARAGRAPHS_TEXT = "## H\n" + "\n".join(f"P{i:02d} " + "b" * 994 + "\n" for i in range(20))


_HUGE_SUMMARY_TEXT = f"---\nsummary: {'s' * 6000}\n---\n" + "d" * 10000
_BAD_FRONTMATTER_TEXT = "---\ntitle: [\n---\n" + "x\n\n" * 5000


def test_chunk_inputs_is_empty_for_a_page_within_the_limit():
    """Verify a page that fits the limit gets no chunks, since its own vector covers it."""
    prefix = "---\ntitle: T\n---\n"

    assert field.chunk_inputs(prefix + "c" * (field.PAGE_LIMIT - len(prefix))) == []


@pytest.mark.parametrize(
    ("text", "header", "body"),
    [
        pytest.param(_SECTIONS_TEXT, "T\nS\n\n", _SECTIONS_BODY, id="sections"),
        pytest.param(
            _SECTIONS_TEXT.replace("\n", "\r\n"),
            "T\nS\n\n",
            _SECTIONS_BODY,
            id="crlf",
        ),
        pytest.param(_PARAGRAPHS_TEXT, "", _PARAGRAPHS_TEXT, id="paragraphs"),
        pytest.param("\u00e9" * 10000, "", "\u00e9" * 10000, id="one-long-line"),
        pytest.param(
            _HUGE_SUMMARY_TEXT,
            "s" * (field.PAGE_LIMIT // 2 - 2) + "\n\n",
            "d" * 10000,
            id="huge-header",
        ),
        pytest.param(_BAD_FRONTMATTER_TEXT, "", _BAD_FRONTMATTER_TEXT, id="bad-frontmatter"),
    ],
)
def test_chunk_inputs_cover_the_body_within_the_limit(text, header, body):
    """Verify every chunk fits the limit and starts with the header, and the chunks rejoin to the body."""
    inputs = field.chunk_inputs(text)

    assert all(len(item.encode("utf-8")) <= field.PAGE_LIMIT for item in inputs)
    assert all(item.startswith(header) for item in inputs)
    parts = [item.removeprefix(header) for item in inputs]
    assert "".join(parts) == body
    assert not any("\ufffd" in part for part in parts)


def test_chunk_inputs_pack_whole_sections():
    """Verify sections that fit are kept whole, two to a chunk."""
    parts = [item.removeprefix("T\nS\n\n") for item in field.chunk_inputs(_SECTIONS_TEXT)]

    assert len(parts) == 4
    assert all(part.startswith("## H") for part in parts)
    assert all(part.count("## H") == 2 for part in parts)


@pytest.mark.parametrize(("fence", "inner_fence"), [("```", "~~~"), ("~~~~", "~~~")])
def test_chunk_inputs_never_split_at_a_hash_line_inside_a_code_fence(fence, inner_fence):
    """Verify a `#` line in a fenced code block is code, so its section stays whole."""
    first = "## A\n" + "a" * 3000 + "\n"
    second = (
        f"## B\n{fence}\n{inner_fence}\n"
        + "b" * 3000
        + "\n# a shell comment\n"
        + "c" * 3000
        + f"\n{fence}\n"
    )
    text = f"---\ntitle: T\nsummary: S\n---\n{first}{second}"

    parts = [item.removeprefix("T\nS\n\n") for item in field.chunk_inputs(text)]

    assert parts == [first, second]


def test_chunk_inputs_split_a_long_section_at_blank_lines():
    """Verify a section over the limit is cut between paragraphs, never inside one."""
    inputs = field.chunk_inputs(_PARAGRAPHS_TEXT)

    assert len(inputs) > 1
    assert inputs[0].startswith("## H\n")
    assert all(item.startswith("P") for item in inputs[1:])


def test_truncate_utf8_cuts_to_the_limit_on_a_character_boundary():
    """Verify the truncated text is at most the limit in bytes and never splits a character."""
    text = "é" * 5000  # 2 bytes each, 10000 bytes

    truncated = field.truncate_utf8(text, field.PAGE_LIMIT)

    assert len(truncated.encode("utf-8")) <= field.PAGE_LIMIT
    assert truncated == "é" * 4096


def test_chunk_body_chunks_text_within_the_limit():
    """Verify a short body becomes one chunk led by the header."""
    assert field.chunk_body("## A\n\nshort\n", header="T\n\n") == ["T\n\n## A\n\nshort\n"]


@pytest.mark.parametrize("body", ["", "\n", "  \n\n"])
def test_chunk_body_of_a_blank_body_is_empty(body):
    """Verify a blank body yields no chunks."""
    assert field.chunk_body(body, header="T\n\n") == []


def test_chunk_header_skips_empty_lines():
    """Verify empty lines drop out and an all-empty header is empty."""
    assert field.chunk_header(["T", "", "S"]) == "T\nS\n\n"
    assert field.chunk_header(["", ""]) == ""
