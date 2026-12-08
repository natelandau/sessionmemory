"""Tests for the search benchmark's fixture parsing and scoring."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from scripts.search_bench import (
    BENCH_DIR,
    BaselineError,
    Case,
    FixtureError,
    Ranking,
    Score,
    _added_ms,
    _check_answers,
    _copy_fields,
    _sweep,
    _word_candidates,
    load_baseline,
    load_cases,
    parse_arguments,
    passes,
    score,
)

from sessionmemory.lib import field, fieldindex, keywords, paths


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
    return Ranking(
        case=_case(answers),
        field_dir=Path("learnings"),
        pages=pages,
        seconds=0.0,
        tokenizer=fieldindex.FIELD_CUTOFFS.words.tokenizer,
    )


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


def test_sweep_scores_each_rule_with_the_shipped_word_rule():
    """Verify an answer only its words find counts as found at every grid point."""
    # Given an answer as far as the background that holds a rare identifier of the query
    pages = [
        fieldindex.Ranked(
            filename=f"bg{n}.md",
            frontmatter="{}",
            distance=0.9,
            words=keywords.WordMatch(
                bm25_rank=1,
                bm25_score=1.0,
                holds_all_terms=True,
                rarest_term_pages=1,
                holds_identifier_term=True,
            )
            if n == 0
            else None,
        )
        for n in range(10)
    ]
    ranking = Ranking(
        case=_case(("bg0.md",)),
        field_dir=Path("learnings"),
        pages=pages,
        seconds=0.0,
        tokenizer=fieldindex.FIELD_CUTOFFS.words.tokenizer,
    )

    # When the grid is swept
    rows = _sweep([ranking])

    # Then no rule misses it
    assert [(row["false_hit"], row["miss"]) for row in rows] == [(0, 0)]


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


def _word_match() -> keywords.WordMatch:
    return keywords.WordMatch(
        bm25_rank=1,
        bm25_score=1.0,
        holds_all_terms=True,
        rarest_term_pages=1,
        holds_identifier_term=True,
    )


def test_hits_uses_the_tokenizer_of_the_rule():
    """Verify a word rule reads the ranking built with its own tokenizer."""
    first, second = keywords.TOKENIZERS[:2]

    def pages(matched: str) -> list[fieldindex.Ranked]:
        return [
            fieldindex.Ranked(
                filename=name,
                frontmatter="{}",
                distance=0.9,
                words=_word_match() if name == matched else None,
            )
            for name in ("a.md", "b.md")
        ]

    ranking = Ranking(
        case=_case(("a.md",)),
        field_dir=Path("learnings"),
        pages=pages("none.md"),
        seconds=0.0,
        words={first: pages("a.md"), second: pages("b.md")},
    )

    def rule(tokenizer: str) -> fieldindex.Cutoffs:
        return replace(
            fieldindex.FIELD_CUTOFFS,
            words=keywords.WordCutoffs(rule=keywords.WordRule.ALL_TERMS, tokenizer=tokenizer),
        )

    assert (ranking.hits(rule(first)), ranking.hits(rule(second))) == (["a.md"], ["b.md"])


def _bar_row(
    set_label: str,
    field_name: str,
    *,
    miss: int = 0,
    false_hit: int = 0,
    correct: int = 5,
    wrong: int = 0,
    form: str = "all",
) -> dict[str, object]:
    return {
        "set": set_label,
        "field": field_name,
        "form": form,
        "miss": miss,
        "false_hit": false_hit,
        "correct": correct,
        "wrong": wrong,
    }


def _rows(
    *,
    set_c_misses: int = 10,
    set_c_logs_misses: int = 0,
    set_a_misses: int = 0,
    set_b_misses: int = 0,
    pooled_misses: int = 0,
    false_hits: int = 0,
    other_group_false_hits: int = 0,
    specs_misses: int = 10,
) -> list[dict[str, object]]:
    return [
        _bar_row("A", "learnings", miss=set_a_misses),
        _bar_row("B", "learnings", miss=set_b_misses),
        _bar_row("C", "learnings", miss=set_c_misses, false_hit=false_hits),
        _bar_row("C", "logs", miss=set_c_logs_misses),
        _bar_row("all", "learnings and logs", false_hit=false_hits, miss=pooled_misses),
        _bar_row("C", "specs", false_hit=other_group_false_hits, miss=specs_misses),
        _bar_row("C", "learnings", miss=99, form="keywords"),
    ]


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        pytest.param({"set_c_misses": 5}, True, id="set-c-misses-halve"),
        pytest.param({"set_c_misses": 6}, False, id="set-c-misses-fall-less-than-half"),
        pytest.param({"set_c_misses": 5, "false_hits": 1}, False, id="one-more-false-hit"),
        pytest.param({"set_c_misses": 5, "set_a_misses": 1}, False, id="one-more-set-a-miss"),
        pytest.param({"set_c_misses": 5, "set_b_misses": 1}, False, id="one-more-set-b-miss"),
        pytest.param({"set_c_misses": 5, "pooled_misses": 1}, False, id="one-more-pooled-miss"),
        pytest.param(
            {"set_c_misses": 0, "set_c_logs_misses": 1},
            False,
            id="set-c-field-rises-while-the-total-halves",
        ),
        pytest.param(
            {"set_c_misses": 5, "other_group_false_hits": 3}, True, id="other-group-is-ignored"
        ),
    ],
)
def test_passes(changes, expected):
    """Verify the acceptance bar over one group's rows, ignoring per-form rows and other groups."""
    assert passes(_rows(**changes), _rows(), group="learnings and logs") is expected


def test_passes_judges_the_specs_group_by_its_own_rows():
    """Verify the specs group halves its own misses and ignores the learnings rows."""
    assert passes(_rows(specs_misses=5), _rows(), group="specs") is True
    assert passes(_rows(specs_misses=6), _rows(), group="specs") is False
    assert passes(_rows(set_c_misses=0), _rows(), group="specs") is False


def test_passes_accepts_a_row_that_returned_nothing():
    """Verify a row with no results, whose precision is None, neither raises nor fails the bar."""
    returned_nothing = {"correct": 0, "wrong": 0}
    candidate = _rows(set_c_misses=5)
    baseline = _rows()
    for rows in (candidate, baseline):
        rows[0].update(returned_nothing)
    assert passes(candidate, baseline, group="learnings and logs") is True


@pytest.mark.parametrize("lacking", ["candidate", "baseline"])
def test_passes_names_a_row_one_side_lacks(lacking):
    """Verify a row present on only one side raises instead of passing unchecked."""
    full, partial = _rows(), _rows()[1:]
    candidate, baseline = (partial, full) if lacking == "candidate" else (full, partial)
    with pytest.raises(BaselineError, match=rf"'A', 'learnings', 'all'.*{lacking}"):
        passes(candidate, baseline, group="learnings and logs")


@pytest.mark.parametrize("content", ["{}", "[]", "not json", '{"defaults": 3}'])
def test_load_baseline_names_the_file_and_key(tmp_path, content):
    """Verify a baseline without a defaults list of rows raises an error naming file and key."""
    path = tmp_path / "baseline.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(BaselineError, match=r"baseline\.json.*defaults"):
        load_baseline(path)


def test_parse_arguments_rejects_a_baseline_without_words(tmp_path):
    """Verify --baseline alone is an error, since only --words reads it."""
    with pytest.raises(SystemExit):
        parse_arguments(["--baseline", str(tmp_path / "b.json")])


def test_passes_rejects_a_drop_hidden_by_rounding():
    """Verify precision is compared unrounded, so 0.3333 falling to 0.33 fails."""
    baseline = [_bar_row("all", "learnings and logs", correct=1, wrong=2)]
    candidate = [_bar_row("all", "learnings and logs", correct=33, wrong=67)]
    assert passes(candidate, baseline, group="learnings and logs") is False


def test_added_ms_takes_the_slowest_field_median():
    """Verify the added time is each field directory's median, then the largest across fields."""
    tokenizer = keywords.TOKENIZERS[0]

    def ranking(field_name: str, added: float, project: str = "invoice-api") -> Ranking:
        return Ranking(
            case=replace(_case(()), field=field_name, project=project),
            field_dir=Path(field_name),
            pages=[],
            seconds=0.0,
            word_seconds={tokenizer: 1.0 + added},
            meaning_seconds=1.0,
        )

    rankings = [
        ranking("learnings", 0.010),
        ranking("learnings", 0.020),
        ranking("learnings", 0.100),
        ranking("logs", 0.005),
        ranking("learnings", 0.030, project="other-api"),
    ]
    assert round(_added_ms(rankings, tokenizer=tokenizer), 3) == 30.0


def test_word_candidates_hold_each_rule_with_and_without_the_identifier_requirement():
    """Verify every candidate shape is swept with the identifier requirement off and on."""
    candidates = _word_candidates()
    without = [replace(c, requires_identifier_term=False) for c in candidates]
    for candidate in candidates:
        assert (
            replace(candidate, requires_identifier_term=not candidate.requires_identifier_term)
            in candidates
        )
    assert len(set(without)) * 2 == len(candidates)
