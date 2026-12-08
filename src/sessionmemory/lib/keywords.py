"""Exact-word matching over page text, a second signal beside the vector search.

Meaning search misses a literal identifier or flag that a query names exactly, so this
module matches the query's words against each page's title and body with SQLite FTS5.

The FTS5 table is built in memory on every search from the sources the caller hands in.
That leaves no stale state to reconcile with the pages and no change to the on-disk
index format. A field holds tens to hundreds of small pages, so the build is cheap.

`match_words` builds the one query: every whitespace-separated token the tokenizer keeps,
as a quoted phrase, joined by `OR`. Quoting keeps FTS5 operators and punctuation (`NOT`,
`NEAR(`, `a:b`, `--flag`) literal, so no query text can raise a syntax error, and a phrase
keeps an identifier such as `sweep.lock` as adjacent tokens. A token the tokenizer empties
(punctuation alone, or under `trigram` fewer than three characters) is not a query term.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

TOKENIZERS: tuple[str, ...] = (
    "unicode61 remove_diacritics 2",
    "porter unicode61 remove_diacritics 2",
    "trigram",
)


@dataclass(frozen=True)
class Source:
    """One page's searchable text."""

    filename: str
    title: str
    body: str


@dataclass(frozen=True)
class WordMatch:
    """How one page matched a query's words.

    Attributes:
        bm25_rank: 1-based position among matching pages, best first.
        bm25_score: Negated FTS5 `bm25()`, so a higher score is a better match.
        holds_all_terms: Whether the page holds every term of the query.
        rarest_term_pages: The fewest pages of the field that hold any one query term
            this page holds.
        holds_identifier_term: Whether the page holds at least one query term whose
            token, as typed, is identifier-shaped.
    """

    bm25_rank: int
    bm25_score: float
    holds_all_terms: bool
    rarest_term_pages: int
    holds_identifier_term: bool


class WordRule(StrEnum):
    """The test that decides whether a word match is strong enough to return."""

    ALL_TERMS = "all-terms"
    RARE_TERM = "rare-term"
    BM25_MARGIN = "bm25-margin"


class Combination(StrEnum):
    """How admitted word matches join the meaning matches."""

    UNION = "union"
    FALLBACK = "fallback"


@dataclass(frozen=True)
class WordCutoffs:
    """The tokenizer, rule, and thresholds that govern word matches.

    Attributes:
        rule: The admission rule, or None to admit no word match.
        tokenizer: One of `TOKENIZERS`.
        combination: How admitted matches join the meaning matches.
        max_pages: For `RARE_TERM`, the most pages the rarest term may appear in.
        ratio: For `BM25_MARGIN`, the multiple of the median score a match must reach.
        requires_identifier_term: Admit only a match that holds an identifier-shaped term.
    """

    rule: WordRule | None
    tokenizer: str = TOKENIZERS[0]
    combination: Combination = Combination.UNION
    max_pages: int = 1
    ratio: float = 1.0
    requires_identifier_term: bool = False

    @property
    def enabled(self) -> bool:
        """Whether any word match can be admitted."""
        return self.rule is not None


WORDS_OFF = WordCutoffs(rule=None)


def is_identifier_shaped(term: str) -> bool:
    """Return whether a query token looks like an identifier, flag, or path.

    Call this to tell a literal name (`sweep.lock`, `--flag`, `VaultCLI`, `v2`) from a
    plain word, so word matching stays aimed at names meaning search tends to miss.

    Args:
        term: One whitespace-separated query token, as typed.

    Returns:
        True when the term holds `.`, `_`, `-`, `/`, or `:`, mixes letters and digits, or
        has an uppercase letter after its first character.
    """
    return (
        any(char in ".-_/:" for char in term)
        or (any(char.isalpha() for char in term) and any(char.isdigit() for char in term))
        or any(char.isupper() for char in term[1:])
    )


def _quote(token: str) -> str:
    """Quote a token as an FTS5 phrase, doubling embedded quotes."""
    return '"' + token.replace('"', '""') + '"'


def _kept_tokens(connection: sqlite3.Connection, *, tokens: list[str], tokenizer: str) -> list[str]:
    """Return the tokens the tokenizer keeps any part of, in query order.

    A phrase the tokenizer empties matches no page, so it is not a query term. Each token is
    one row of a probe table, and a row with any vocabulary instance holds a kept token.
    """
    connection.execute(f"CREATE VIRTUAL TABLE probe USING fts5(text, tokenize='{tokenizer}')")
    connection.execute("CREATE VIRTUAL TABLE probe_vocab USING fts5vocab(probe, 'instance')")
    connection.executemany("INSERT INTO probe (rowid, text) VALUES (?, ?)", list(enumerate(tokens)))
    kept_rows = {row[0] for row in connection.execute("SELECT DISTINCT doc FROM probe_vocab")}
    return [token for row, token in enumerate(tokens) if row in kept_rows]


def match_words(sources: Sequence[Source], query: str, *, tokenizer: str) -> dict[str, WordMatch]:
    """Find the pages whose title or body holds any word of the query.

    Args:
        sources: The pages to search.
        query: The raw query text.
        tokenizer: One of `TOKENIZERS`.

    Returns:
        The matching pages keyed by filename. Empty when no token of the query matches.

    Raises:
        ValueError: If `tokenizer` is not in `TOKENIZERS`.
    """
    if tokenizer not in TOKENIZERS:
        msg = f"Unknown tokenizer {tokenizer!r}; expected one of {TOKENIZERS}"
        raise ValueError(msg)
    connection = sqlite3.connect(":memory:")
    try:
        terms = _kept_tokens(connection, tokens=query.split(), tokenizer=tokenizer)
        phrases = [_quote(token) for token in terms]
        if not phrases:
            return {}
        connection.execute(
            f"CREATE VIRTUAL TABLE words USING fts5(filename UNINDEXED, title, body, tokenize='{tokenizer}')"
        )
        connection.executemany(
            "INSERT INTO words (filename, title, body) VALUES (?, ?, ?)",
            [(source.filename, source.title, source.body) for source in sources],
        )
        ranked = connection.execute(
            "SELECT filename, bm25(words) FROM words WHERE words MATCH ? "
            "ORDER BY bm25(words), filename",
            (" OR ".join(phrases),),
        ).fetchall()
        pages_by_phrase = [
            {
                row[0]
                for row in connection.execute(
                    "SELECT filename FROM words WHERE words MATCH ?", (phrase,)
                )
            }
            for phrase in phrases
        ]
    finally:
        connection.close()

    matches: dict[str, WordMatch] = {}
    for rank, (filename, score) in enumerate(ranked, start=1):
        held = [pages for pages in pages_by_phrase if filename in pages]
        holds_identifier_term = any(
            filename in pages and is_identifier_shaped(term)
            for term, pages in zip(terms, pages_by_phrase, strict=True)
        )
        matches[filename] = WordMatch(
            bm25_rank=rank,
            bm25_score=-score,
            holds_all_terms=len(held) == len(phrases),
            rarest_term_pages=min(len(pages) for pages in held),
            holds_identifier_term=holds_identifier_term,
        )
    return matches


def admits(match: WordMatch, rule: WordCutoffs, *, median_score: float) -> bool:
    """Decide whether a word match is strong enough to return.

    Args:
        match: The page's match.
        rule: The cutoffs to apply.
        median_score: The median `bm25_score` across the field's matching pages.

    Returns:
        True when the match passes `rule`. Always False when `rule` is not enabled.
    """
    if not rule.enabled or (rule.requires_identifier_term and not match.holds_identifier_term):
        return False
    if rule.rule is WordRule.ALL_TERMS:
        return match.holds_all_terms
    if rule.rule is WordRule.RARE_TERM:
        return match.rarest_term_pages <= rule.max_pages
    return match.bm25_score >= rule.ratio * median_score
