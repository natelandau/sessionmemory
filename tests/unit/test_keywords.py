"""Tests for the exact-word match over page text."""

from __future__ import annotations

import pytest

from sessionmemory.lib import keywords
from sessionmemory.lib.keywords import Source, WordCutoffs, WordMatch, WordRule


@pytest.mark.parametrize("tokenizer", keywords.TOKENIZERS)
@pytest.mark.parametrize(
    "query",
    [
        "--",
        "NOT",
        '"',
        "*",
        "NEAR(",
        "a:b",
        "^x",
        "(",
        "café",
        "--keep-settings",
        'say "hi"',
        "NOT NEAR AND",
    ],
)
def test_match_words_never_raises_on_operator_text(query: str, tokenizer: str) -> None:
    """Verify any query text is searched literally and never reaches the FTS5 parser."""
    sources = [
        Source(filename="a.md", title="First", body="some body"),
        Source(filename="b.md", title="Second", body="other body"),
    ]
    result = keywords.match_words(sources, query, tokenizer=tokenizer)
    assert isinstance(result, dict)
    if query in {"--", '"', "*", "("}:
        assert result == {}


@pytest.mark.parametrize(
    ("query", "body"),
    [('say "hi"', 'they said "hi" twice'), ("NOT NEAR AND", "do NOT retry")],
)
def test_match_words_treats_quotes_and_operators_as_words(query: str, body: str) -> None:
    """Verify an embedded quote or an FTS5 operator word matches the page holding it."""
    sources = [
        Source(filename="a.md", title="A", body=body),
        Source(filename="b.md", title="B", body="unrelated text"),
    ]
    result = keywords.match_words(sources, query, tokenizer=keywords.TOKENIZERS[0])
    assert set(result) == {"a.md"}


def test_match_words_finds_an_identifier() -> None:
    """Verify a dotted identifier matches the page that holds it."""
    sources = [
        Source(filename="a.md", title="A", body="the `sweep.lock` file"),
        Source(filename="b.md", title="B", body="unrelated text"),
    ]
    result = keywords.match_words(sources, "sweep.lock", tokenizer=keywords.TOKENIZERS[0])
    assert set(result) == {"a.md"}
    assert result["a.md"].bm25_rank == 1
    assert result["a.md"].holds_all_terms is True
    assert result["a.md"].rarest_term_pages == 1


def test_match_words_ranks_more_terms_first() -> None:
    """Verify a page holding every term outranks a page holding one."""
    sources = [
        Source(filename="a.md", title="A", body="retry backoff"),
        Source(filename="b.md", title="B", body="retry"),
    ]
    result = keywords.match_words(sources, "retry backoff", tokenizer=keywords.TOKENIZERS[0])
    assert result["a.md"].bm25_rank == 1
    assert result["b.md"].bm25_rank == 2
    assert result["b.md"].holds_all_terms is False


@pytest.mark.parametrize(
    ("tokenizer", "query", "bodies", "expected"),
    [
        (keywords.TOKENIZERS[0], "retry & backoff", ["retry backoff"], True),
        ("trigram", "retry to sweep", ["retry sweep"], True),
        (keywords.TOKENIZERS[0], "retry flux", ["retry backoff", "retry"], False),
    ],
)
def test_holds_all_terms_ignores_tokens_the_tokenizer_drops(
    tokenizer: str, query: str, bodies: list[str], expected: bool
) -> None:
    """Verify only a phrase the tokenizer keeps counts as a term, even if no page holds it."""
    sources = [Source(filename=f"{i}.md", title="T", body=body) for i, body in enumerate(bodies)]
    result = keywords.match_words(sources, query, tokenizer=tokenizer)
    assert result["0.md"].holds_all_terms is expected


def test_match_words_matches_the_title() -> None:
    """Verify a token in the title alone is enough to match."""
    sources = [Source(filename="a.md", title="Zebra notes", body="nothing here")]
    result = keywords.match_words(sources, "zebra", tokenizer=keywords.TOKENIZERS[0])
    assert set(result) == {"a.md"}


def test_match_words_strips_diacritics() -> None:
    """Verify an unaccented query matches an accented word."""
    sources = [Source(filename="a.md", title="A", body="café")]
    result = keywords.match_words(sources, "cafe", tokenizer=keywords.TOKENIZERS[0])
    assert set(result) == {"a.md"}


def test_match_words_rejects_an_unknown_tokenizer() -> None:
    """Verify a tokenizer outside the allowed set is refused before reaching SQL."""
    with pytest.raises(ValueError, match="Unknown tokenizer"):
        keywords.match_words([], "x", tokenizer="ascii; DROP TABLE words")


def _match(
    *, all_terms: bool = False, rarest: int = 1, score: float = 1.0, identifier: bool = False
) -> WordMatch:
    return WordMatch(
        bm25_rank=1,
        bm25_score=score,
        holds_all_terms=all_terms,
        rarest_term_pages=rarest,
        holds_identifier_term=identifier,
    )


@pytest.mark.parametrize(
    ("rule", "match", "median_score", "expected"),
    [
        (WordCutoffs(rule=WordRule.ALL_TERMS), _match(all_terms=True), 0.0, True),
        (WordCutoffs(rule=WordRule.ALL_TERMS), _match(all_terms=False), 0.0, False),
        (WordCutoffs(rule=WordRule.RARE_TERM, max_pages=2), _match(rarest=2), 0.0, True),
        (WordCutoffs(rule=WordRule.RARE_TERM, max_pages=2), _match(rarest=3), 0.0, False),
        (WordCutoffs(rule=WordRule.BM25_MARGIN, ratio=1.5), _match(score=3.0), 2.0, True),
        (WordCutoffs(rule=WordRule.BM25_MARGIN, ratio=1.5), _match(score=2.9), 2.0, False),
        (keywords.WORDS_OFF, _match(all_terms=True, rarest=1, score=99.0), 0.0, False),
        (
            WordCutoffs(rule=WordRule.ALL_TERMS, requires_identifier_term=True),
            _match(all_terms=True, identifier=False),
            0.0,
            False,
        ),
        (
            WordCutoffs(rule=WordRule.ALL_TERMS, requires_identifier_term=True),
            _match(all_terms=True, identifier=True),
            0.0,
            True,
        ),
    ],
)
def test_admits(rule: WordCutoffs, match: WordMatch, median_score: float, expected: bool) -> None:
    """Verify each rule admits and rejects at its boundary, and no rule admits nothing."""
    assert keywords.admits(match, rule, median_score=median_score) is expected


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        *(
            (term, True)
            for term in (
                "sweep.lock",
                "--keep-settings",
                "relay_job_edges",
                "src/app",
                "a:b",
                "0009_unique",
                "v2",
                "VaultCLI",
                "SIGHUP",
                "camelCase",
            )
        ),
        *((term, False) for term in ("daily", "Postgres", "again", "I", "A")),
    ],
)
def test_is_identifier_shaped(term: str, expected: bool) -> None:
    """Verify punctuation, letter-digit mixes, and inner capitals mark an identifier."""
    assert keywords.is_identifier_shaped(term) is expected


@pytest.mark.parametrize(
    ("query", "body", "expected"),
    [
        ("sweep.lock retry", "sweep.lock retry", True),
        ("retry backoff", "retry backoff", False),
        ("sweep.lock retry", "retry", False),
        ("-- retry", "retry", False),
    ],
)
def test_match_words_reports_an_identifier_term(query: str, body: str, expected: bool) -> None:
    """Verify the page must hold an identifier-shaped query term, not merely any term."""
    sources = [Source(filename="a.md", title="T", body=body)]
    result = keywords.match_words(sources, query, tokenizer=keywords.TOKENIZERS[0])
    assert result["a.md"].holds_identifier_term is expected
