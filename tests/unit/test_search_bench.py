"""Tests for the search benchmark's fixture parsing and scoring."""

from __future__ import annotations

from pathlib import Path

import pytest
from scripts.search_bench import (
    BENCH_DIR,
    Case,
    FixtureError,
    Ranking,
    Score,
    _check_answers,
    _copy_fields,
    _sweep,
    load_cases,
    parse_arguments,
    score,
)

from sessionmemory.lib import field, fieldindex, paths


def _case(answers: tuple[str, ...]) -> Case:
    return Case(
        set="A",
        project="invoice-api",
        field="learnings",
        form="keywords",
        query="q",
        answers=frozenset(answers),
    )


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        pytest.param(
            [(("a.md",), ["a.md"])],
            Score(answered=1, unanswered=0, miss=0, false_hit=0, wrong=0, correct=1, first=1),
            id="answer-first",
        ),
        pytest.param(
            [(("a.md",), ["b.md", "a.md"])],
            Score(answered=1, unanswered=0, miss=0, false_hit=0, wrong=1, correct=1, first=0),
            id="answer-second-counts-one-wrong",
        ),
        pytest.param(
            [(("a.md", "b.md"), ["b.md"])],
            Score(answered=1, unanswered=0, miss=0, false_hit=0, wrong=0, correct=1, first=1),
            id="any-listed-answer-counts",
        ),
        pytest.param(
            [(("a.md",), [])],
            Score(answered=1, unanswered=0, miss=1, false_hit=0, wrong=0, correct=0, first=0),
            id="nothing-returned-is-a-miss",
        ),
        pytest.param(
            [(("a.md",), ["b.md", "c.md"])],
            Score(answered=1, unanswered=0, miss=1, false_hit=0, wrong=2, correct=0, first=0),
            id="only-non-answers-is-a-miss",
        ),
        pytest.param(
            [((), ["b.md", "c.md"])],
            Score(answered=0, unanswered=1, miss=0, false_hit=1, wrong=2, correct=0, first=0),
            id="unanswered-with-hits-is-one-false-hit",
        ),
        pytest.param(
            [((), [])],
            Score(answered=0, unanswered=1, miss=0, false_hit=0, wrong=0, correct=0, first=0),
            id="unanswered-and-empty-is-right",
        ),
    ],
)
def test_score_counts_as_the_search_specs_do(results, expected):
    """Verify misses, false hits, wrong hits, and first-ranked answers are counted per case."""
    assert score([(_case(answers), hits) for answers, hits in results]) == expected


@pytest.mark.parametrize(
    ("counts", "expected"),
    [
        pytest.param(
            Score(answered=4, unanswered=0, miss=1, false_hit=0, wrong=1, correct=3, first=3),
            (0.75, 0.75),
            id="answers-and-wrong-results",
        ),
        pytest.param(
            Score(answered=0, unanswered=2, miss=0, false_hit=0, wrong=0, correct=0, first=0),
            (None, None),
            id="nothing-returned-or-answered",
        ),
    ],
)
def test_score_precision_and_recall_match_the_bench_readme(counts, expected):
    """Verify precision counts returned answers and recall counts answered cases that hit."""
    assert (counts.precision, counts.recall) == expected


@pytest.mark.parametrize(
    ("case", "message"),
    [
        pytest.param(
            'project = "p"\nfield = "learnings"\nform = "keywords"\nquery = "q"',
            "lacks answers",
            id="missing-answers",
        ),
        pytest.param(
            'project = "p"\nfield = "plans"\nform = "keywords"\nquery = "q"\nanswers = []',
            "field 'plans'",
            id="unknown-field",
        ),
        pytest.param(
            'project = "p"\nfield = "logs"\nform = "keywords"\nquery = "q"\nanswers = "a.md"',
            "list of filenames",
            id="answers-not-a-list",
        ),
        pytest.param(
            'project = "p"\nfield = "logs"\nform = "phrase"\nquery = "q"\nanswers = []',
            "form 'phrase'",
            id="unknown-form",
        ),
    ],
)
def test_load_cases_rejects_a_case_it_cannot_score(case, message):
    """Verify a malformed case stops the run instead of being scored wrongly."""
    with pytest.raises(FixtureError, match=message):
        load_cases(f"[[case]]\n{case}\n")


def test_load_cases_reads_answers_as_a_set():
    """Verify a valid case loads with its answers and an empty list means no answer."""
    cases = load_cases(
        '[[case]]\nproject = "p"\nfield = "specs"\nform = "identifier"\nquery = "q"\n'
        'answers = ["a.md", "b.md"]\n\n'
        '[[case]]\nproject = "p"\nfield = "logs"\nform = "question"\nquery = "q2"\nanswers = []\n'
    )
    assert [(case.field, case.answers) for case in cases] == [
        ("specs", frozenset({"a.md", "b.md"})),
        ("logs", frozenset()),
    ]


def _ranking(answers: tuple[str, ...], distances: dict[str, float]) -> Ranking:
    pages = [
        fieldindex.Ranked(filename=name, frontmatter="{}", distance=distance)
        for name, distance in sorted(distances.items(), key=lambda item: item[1])
    ]
    return Ranking(case=_case(answers), field_dir=Path("learnings"), pages=pages, seconds=0.0)


def test_sweep_keeps_only_rules_that_trade_a_false_hit_for_fewer_misses():
    """Verify the frontier lists each false-hit count only when it buys fewer misses."""
    # Given an answer at 0.40 and an unanswered query whose nearest page sits at 0.38
    background = {f"bg{n}.md": 0.9 for n in range(10)}
    rankings = [
        _ranking(("a.md",), {"a.md": 0.40, **background}),
        _ranking((), {"b.md": 0.38, **background}),
    ]

    # When the grid is swept
    rows = _sweep(rankings)

    # Then the frontier runs from no false hit with a miss to one false hit with none
    assert [(row["false_hit"], row["miss"]) for row in rows] == [(0, 1), (1, 0)]


def test_sweep_of_no_cases_reports_no_rule():
    """Verify a group the fixture never names yields no frontier."""
    assert _sweep([]) == []


def test_parse_arguments_defaults_to_the_repository_corpus(monkeypatch, tmp_path):
    """Verify the benchmark reads the repository corpus, never the configured vault."""
    monkeypatch.setenv("SESSIONMEMORY_VAULT", str(tmp_path / "personal"))
    arguments = parse_arguments([])
    repo = Path(__file__).resolve().parents[2]
    assert arguments.fixture == repo / "bench" / "fixture.toml"
    assert arguments.vault == repo / "bench" / "vault"


def test_parse_arguments_reads_a_named_vault_and_fixture(tmp_path):
    """Verify a private fixture runs against a vault named on the command line."""
    arguments = parse_arguments([str(tmp_path / "f.toml"), "--vault", str(tmp_path / "v")])
    assert (arguments.fixture, arguments.vault) == (tmp_path / "f.toml", tmp_path / "v")


def test_bench_fixture_answers_exist_in_the_bench_vault(tmp_path):
    """Verify every answer the repository fixture names is a page in the bench vault."""
    cases = load_cases((BENCH_DIR / "fixture.toml").read_text(encoding="utf-8"))
    copies = _copy_fields(BENCH_DIR / "vault", cases, tmp_path)
    _check_answers(cases, copies)
    assert cases


def test_bench_fields_measure_against_their_own_background():
    """Verify every field the fixture asks holds enough pages to use its own median distance.

    A field under `fieldindex.MIN_BACKGROUND_PAGES` pages falls back to a fixed background,
    so the benchmark would stop measuring the median rule for that field.
    """
    cases = load_cases((BENCH_DIR / "fixture.toml").read_text(encoding="utf-8"))
    small = {
        (case.project, case.field)
        for case in cases
        if len(field.iter_pages(paths.project_dir(BENCH_DIR / "vault", case.project) / case.field))
        < fieldindex.MIN_BACKGROUND_PAGES
    }
    assert cases
    assert small == set()
