"""Score search cutoffs against a fixture of labeled queries.

The thresholds in `lib/fieldindex.py` may change only by re-measuring, and this is the
measurement. By default it reads the invented corpus in `bench/`: `bench/fixture.toml`
labels pages in `bench/vault`. It never reads the configured vault:

    uv run python scripts/search_bench.py [--sweep] [--json]

A private fixture names real vault pages, so it lives outside the repository. Run it by
passing both paths:

    uv run python scripts/search_bench.py FIXTURE --vault VAULT [--sweep] [--json]

Each case is one query against one field of one project, with the filenames that answer
it (an empty list when nothing does):

    [[case]]
    set = "A"            # a label for grouping results; it changes nothing
    project = "invoice-api"
    field = "learnings"  # learnings | logs | specs
    form = "keywords"    # keywords | question | identifier
    query = "stripe webhook retries"
    answers = ["stripe-retries-webhooks-for-three-days.md"]

Every field the fixture names is copied to a temporary directory first, since a search
refreshes the index it reads and a benchmark must never write into the vault. The real
embedding model always runs, because the test stub's distances measure nothing.

Each query is ranked once, with the tokenizer its group's shipped cutoffs match words with.
Every rule is then applied to that same ranking through `fieldindex.apply_cutoffs`, the step
`search` runs, so a sweep costs no extra embedding and the defaults measure the shipped rule.

`--words` also ranks each query without words and once per tokenizer in
`keywords.TOKENIZERS`, then sweeps every word rule, parameter, tokenizer, and combination
over each group's shipped vector cutoffs. It prints one table per group, with the median time the word match adds to a
search (`added_ms`, the slowest field of the group). `--baseline FILE` names an earlier
`--json` output. Its `defaults` rows are the bar a candidate is judged against in the
`passes` column: set C misses at least halve, no row gains a false hit, set A misses and
every row's precision do not worsen, and `added_ms` stays within `MAX_ADDED_MS`. Without
`--baseline` the column shows `-`.
"""

from __future__ import annotations

import argparse
import json
import shutil
import statistics
import tempfile
import time
import tomllib
from dataclasses import asdict, dataclass, fields, replace
from dataclasses import field as dataclass_field
from itertools import product
from pathlib import Path
from typing import cast

from nclutils import pp
from rich.table import Table

from sessionmemory.commands._common import emit_json
from sessionmemory.lib import embed, fieldindex, keywords, paths

BENCH_DIR = Path(__file__).resolve().parent.parent / "bench"

FORMS = ("keywords", "question", "identifier")

SWEEP_DISTANCES = tuple(round(0.35 + step * 0.01, 2) for step in range(16))
SWEEP_MARGINS = tuple(round(0.11 + step * 0.02, 2) for step in range(6))
SWEEP_DROPS = tuple(round(0.02 + step * 0.01, 2) for step in range(7))
SWEEP_WINDOWS = (5, 11)
SWEEP_MAX_PAGES = (1, 2, 3, 4, 5)
SWEEP_RATIOS = tuple(round(1.0 + step * 0.25, 2) for step in range(9))

MAX_ADDED_MS = 30.0
LEARNINGS_AND_LOGS = "learnings and logs"
# Each cutoff group, the fields or specs, with whether it holds the specs.
GROUPS: tuple[tuple[str, bool], ...] = ((LEARNINGS_AND_LOGS, False), (paths.SPECS_DIR, True))


@dataclass(frozen=True)
class Case:
    """One labeled query."""

    set: str
    project: str
    field: str
    form: str
    query: str
    answers: frozenset[str]


@dataclass(frozen=True)
class Score:
    """How one rule did on a group of cases, counted as the search specs count.

    A miss is an answered query that returned none of its answers, a false hit is an
    unanswered query that returned anything, wrong is every returned non-answer,
    correct is every returned answer, and first is an answered query whose top hit is an
    answer.
    """

    answered: int
    unanswered: int
    miss: int
    false_hit: int
    wrong: int
    correct: int
    first: int

    @property
    def precision(self) -> float | None:
        """The share of returned results that are answers, or None when nothing returned."""
        returned = self.correct + self.wrong
        return round(self.correct / returned, 2) if returned else None

    @property
    def recall(self) -> float | None:
        """The share of answered cases that returned an answer, or None with none answered."""
        return round((self.answered - self.miss) / self.answered, 2) if self.answered else None


COUNTS = [count.name for count in fields(Score)]
MEASURES = [*COUNTS, "precision", "recall"]


def _measures(counts: Score) -> dict[str, object]:
    return {**asdict(counts), "precision": counts.precision, "recall": counts.recall}


@dataclass(frozen=True)
class Ranking:
    """One case ranked against its copied field.

    Attributes:
        pages: The ranking `search` builds, with word matches from `tokenizer`.
        seconds: How long `pages` took to rank.
        tokenizer: The tokenizer `pages` was ranked with, or None for no word matches.
        words: Under `--words`, the ranking built with each tokenizer.
        word_seconds: Under `--words`, how long each tokenizer's ranking took.
        meaning_seconds: Under `--words`, how long a ranking without words took.
    """

    case: Case
    field_dir: Path
    pages: list[fieldindex.Ranked]
    seconds: float
    tokenizer: str | None = None
    words: dict[str, list[fieldindex.Ranked]] = dataclass_field(default_factory=dict)
    word_seconds: dict[str, float] = dataclass_field(default_factory=dict)
    meaning_seconds: float = 0.0

    def hits(
        self,
        cutoffs: fieldindex.Cutoffs | None = None,
        *,
        words: keywords.WordCutoffs | None = None,
    ) -> list[str]:
        """Return what `search` returns for this case under `cutoffs`, or its defaults, as filenames.

        `words` replaces the word rule of those cutoffs. A rule that matches words reads the
        ranking built with its own tokenizer.
        """
        cutoffs = cutoffs or fieldindex.default_cutoffs(self.field_dir)
        if words is not None:
            cutoffs = replace(cutoffs, words=words)
        ranking = (
            self.words[cutoffs.words.tokenizer]
            if cutoffs.words.enabled and cutoffs.words.tokenizer != self.tokenizer
            else self.pages
        )
        return [
            admitted.page.filename
            for admitted in fieldindex.apply_cutoffs(
                ranking,
                cutoffs,
                limit=fieldindex.DEFAULT_LIMIT,
                exclude=fieldindex.default_exclude(self.field_dir),
            )
        ]


class BaselineError(ValueError):
    """A baseline whose rows cannot be compared with the candidate rows."""


class FixtureError(ValueError):
    """A fixture case that cannot be scored."""


def load_cases(text: str) -> list[Case]:
    """Parse a fixture, rejecting a case the benchmark would score wrongly.

    Args:
        text: The fixture's TOML.

    Returns:
        list[Case]: Every case, in file order.

    Raises:
        FixtureError: If a case misses a key, lists its answers as anything but filenames,
            or names an unknown field or form.
    """
    cases = []
    for number, raw in enumerate(tomllib.loads(text).get("case", []), start=1):
        missing = [
            key for key in ("project", "field", "form", "query", "answers") if key not in raw
        ]
        if missing:
            msg = f"case {number} ({raw.get('query', '?')!r}) lacks {', '.join(missing)}"
            raise FixtureError(msg)
        if raw["field"] not in paths.INDEX_DIRS:
            msg = f"case {number} names field {raw['field']!r}; expected one of {paths.INDEX_DIRS}"
            raise FixtureError(msg)
        if not isinstance(raw["answers"], list) or not all(
            isinstance(name, str) for name in raw["answers"]
        ):
            msg = f"case {number} ({raw['query']!r}) needs answers as a list of filenames"
            raise FixtureError(msg)
        if raw["form"] not in FORMS:
            msg = f"case {number} names form {raw['form']!r}; expected one of {FORMS}"
            raise FixtureError(msg)
        cases.append(
            Case(
                set=str(raw.get("set", "")),
                project=raw["project"],
                field=raw["field"],
                form=raw["form"],
                query=raw["query"],
                answers=frozenset(raw["answers"]),
            )
        )
    return cases


def score(results: list[tuple[Case, list[str]]]) -> Score:
    """Count misses, false hits, wrong hits, and first-ranked answers.

    Args:
        results: Each case with the filenames the rule returned for it, best first.

    Returns:
        Score: The counts over every case given.
    """
    answered = [(case, hits) for case, hits in results if case.answers]
    unanswered = [hits for case, hits in results if not case.answers]
    return Score(
        answered=len(answered),
        unanswered=len(unanswered),
        miss=sum(1 for case, hits in answered if not case.answers.intersection(hits)),
        false_hit=sum(1 for hits in unanswered if hits),
        wrong=sum(1 for case, hits in results for hit in hits if hit not in case.answers),
        correct=sum(1 for case, hits in results for hit in hits if hit in case.answers),
        first=sum(1 for case, hits in answered if hits and hits[0] in case.answers),
    )


def _copy_fields(vault: Path, cases: list[Case], into: Path) -> dict[tuple[str, str], Path]:
    copies = {}
    for project, field in sorted({(case.project, case.field) for case in cases}):
        source = paths.project_dir(vault, project) / field
        if not source.is_dir():
            msg = f"{project}/{field} is not a directory in {vault}"
            raise FixtureError(msg)
        # The copy keeps the directory's name, since `fieldindex` picks the specs rules by it.
        target = into / project / field
        shutil.copytree(source, target)
        copies[project, field] = target
    return copies


def _check_answers(cases: list[Case], copies: dict[tuple[str, str], Path]) -> None:
    for case in cases:
        field_dir = copies[case.project, case.field]
        absent = sorted(name for name in case.answers if not (field_dir / name).is_file())
        if absent:
            msg = f"{case.query!r}: {case.project}/{case.field} has no {', '.join(absent)}"
            raise FixtureError(msg)


def _shipped_tokenizer(field_dir: Path) -> str | None:
    """Return the tokenizer `search` matches words with in `field_dir`, or None when words are off."""
    words = fieldindex.default_cutoffs(field_dir).words
    return words.tokenizer if words.enabled else None


def _timed_rank(
    field_dir: Path, embedder: embed.Embedder, query: str, *, tokenizer: str | None
) -> tuple[list[fieldindex.Ranked], float]:
    started = time.perf_counter()
    pages = fieldindex.rank_pages(field_dir, embedder, query, tokenizer=tokenizer)
    return pages, time.perf_counter() - started


def _rank_all(
    cases: list[Case], copies: dict[tuple[str, str], Path], *, with_words: bool
) -> list[Ranking]:
    embedder = embed.default_embedder()
    # Refresh every copy before timing, so no query pays for embedding the pages.
    for field_dir in copies.values():
        fieldindex.refresh(field_dir, embedder)
    rankings = []
    for case in cases:
        field_dir = copies[case.project, case.field]
        tokenizer = _shipped_tokenizer(field_dir)
        pages, seconds = _timed_rank(field_dir, embedder, case.query, tokenizer=tokenizer)
        words: dict[str, list[fieldindex.Ranked]] = {}
        word_seconds: dict[str, float] = {}
        meaning_seconds = 0.0
        if with_words:
            _pages, meaning_seconds = _timed_rank(field_dir, embedder, case.query, tokenizer=None)
            for word_tokenizer in keywords.TOKENIZERS:
                words[word_tokenizer], word_seconds[word_tokenizer] = _timed_rank(
                    field_dir, embedder, case.query, tokenizer=word_tokenizer
                )
        rankings.append(
            Ranking(
                case=case,
                field_dir=field_dir,
                pages=pages,
                seconds=seconds,
                tokenizer=tokenizer,
                words=words,
                word_seconds=word_seconds,
                meaning_seconds=meaning_seconds,
            )
        )
    return rankings


def _rankings_in_group(rankings: list[Ranking], *, for_specs: bool) -> list[Ranking]:
    """Return the rankings of one cutoff group: the specs, or the learnings and logs."""
    return [r for r in rankings if (r.case.field == paths.SPECS_DIR) is for_specs]


def _row(
    label: tuple[str, str, str],
    rankings: list[Ranking],
    words: keywords.WordCutoffs | None = None,
) -> dict[str, object]:
    counts = score([(ranking.case, ranking.hits(words=words)) for ranking in rankings])
    median_ms = statistics.median(ranking.seconds for ranking in rankings) * 1000
    return {
        "set": label[0],
        "field": label[1],
        "form": label[2],
        **_measures(counts),
        "median_ms": round(median_ms, 1),
    }


def _default_rows(
    rankings: list[Ranking], words: keywords.WordCutoffs | None = None
) -> list[dict[str, object]]:
    """Score the default cutoffs per set, field, and form, then pooled as `bench/README.md` reports.

    The pooled rows are each set and field over every form, each cutoff group (the fields
    or specs), and every case. With `words`, each group's vector cutoffs gain that word rule.
    """
    by_form: dict[tuple[str, str, str], list[Ranking]] = {}
    by_set: dict[tuple[str, str, str], list[Ranking]] = {}
    for ranking in rankings:
        case = ranking.case
        by_form.setdefault((case.set, case.field, case.form), []).append(ranking)
        by_set.setdefault((case.set, case.field, "all"), []).append(ranking)
    by_group = {
        ("all", group, "all"): grouped
        for group, for_specs in GROUPS
        if (grouped := _rankings_in_group(rankings, for_specs=for_specs))
    }
    return [
        *(_row(label, by_form[label], words) for label in sorted(by_form)),
        *(_row(label, by_set[label], words) for label in sorted(by_set)),
        *(_row(label, grouped, words) for label, grouped in by_group.items()),
        _row(("all", "all", "all"), rankings, words),
    ]


# The `field` values of each group's rows: its own fields, and the group's pooled row.
_GROUP_FIELDS = {
    group: frozenset(
        {group, *(name for name in paths.INDEX_DIRS if (name == paths.SPECS_DIR) is for_specs)}
    )
    for group, for_specs in GROUPS
}


def _precision(row: dict[str, object]) -> float | None:
    correct, wrong = _count(row, "correct"), _count(row, "wrong")
    return correct / (correct + wrong) if correct + wrong else None


def _count(row: dict[str, object], key: str) -> int:
    return cast("int", row[key])


def _precision_fell(old: dict[str, object], new: dict[str, object]) -> bool:
    old_precision, new_precision = _precision(old), _precision(new)
    if old_precision is None:
        return False
    if new_precision is None:
        return old_precision > 0
    return new_precision < old_precision


def passes(
    candidate: list[dict[str, object]], baseline: list[dict[str, object]], *, group: str
) -> bool:
    """Judge a candidate rule against the baseline over one group's rows.

    The bar: set C misses fall to at most half the baseline's, no row gains a false hit
    or a miss, and no row's unrounded precision falls. Only rows over every form count,
    matched by set, field, and form.

    Args:
        candidate: The `defaults` rows scored with the candidate rule.
        baseline: The `defaults` rows of the earlier run.
        group: `"learnings and logs"` or `"specs"`.

    Returns:
        bool: Whether the candidate meets the bar.

    Raises:
        BaselineError: If a row of the group is in one list and not the other.
    """
    group_fields = _GROUP_FIELDS[group]

    def keyed(rows: list[dict[str, object]]) -> dict[tuple[object, object, object], dict]:
        return {
            (row["set"], row["field"], row["form"]): row
            for row in rows
            if row["form"] == "all" and row["field"] in group_fields
        }

    before, after = keyed(baseline), keyed(candidate)
    for key in sorted(before.keys() ^ after.keys(), key=str):
        lacking = "candidate" if key in before else "baseline"
        msg = f"row (set, field, form) = {key} is missing from the {lacking} rows"
        raise BaselineError(msg)
    matched = [(before[key], after[key]) for key in before]
    set_c = [(old, new) for old, new in matched if old["set"] == "C"]
    baseline_misses = sum(_count(old, "miss") for old, _ in set_c)
    if sum(_count(new, "miss") for _, new in set_c) > baseline_misses // 2:
        return False
    return not any(
        _count(new, "false_hit") > _count(old, "false_hit")
        or _count(new, "miss") > _count(old, "miss")
        or _precision_fell(old, new)
        for old, new in matched
    )


def _added_ms(rankings: list[Ranking], *, tokenizer: str) -> float:
    """Return the largest per-field-directory median time `tokenizer` adds, in milliseconds."""
    by_field: dict[tuple[str, str], list[float]] = {}
    for ranking in rankings:
        by_field.setdefault((ranking.case.project, ranking.case.field), []).append(
            ranking.word_seconds[tokenizer] - ranking.meaning_seconds
        )
    return max((statistics.median(added) * 1000 for added in by_field.values()), default=0.0)


# Each word rule with the parameter it is swept over: (rule, max_pages, ratio).
RULE_SHAPES: list[tuple[keywords.WordRule, int, float]] = [
    (keywords.WordRule.ALL_TERMS, 1, 1.0),
    *((keywords.WordRule.RARE_TERM, max_pages, 1.0) for max_pages in SWEEP_MAX_PAGES),
    *((keywords.WordRule.BM25_MARGIN, 1, ratio) for ratio in SWEEP_RATIOS),
]


def _word_candidates() -> list[keywords.WordCutoffs]:
    """Return every word rule with each parameter, tokenizer, and combination."""
    return [
        keywords.WordCutoffs(
            rule=rule,
            tokenizer=tokenizer,
            combination=combination,
            max_pages=max_pages,
            ratio=ratio,
            requires_identifier_term=requires_identifier_term,
        )
        for (rule, max_pages, ratio), tokenizer, combination, requires_identifier_term in product(
            RULE_SHAPES, keywords.TOKENIZERS, keywords.Combination, (False, True)
        )
    ]


def _word_label(words: keywords.WordCutoffs) -> str:
    match words.rule:
        case keywords.WordRule.RARE_TERM:
            label = f"{words.rule} <= {words.max_pages} pages"
        case keywords.WordRule.BM25_MARGIN:
            label = f"{words.rule} >= {words.ratio:.2f}x median"
        case _:
            label = str(words.rule)
    return f"{label} + identifier" if words.requires_identifier_term else label


def _word_rows(
    rankings: list[Ranking], baseline: list[dict[str, object]] | None
) -> dict[str, list[dict[str, object]]]:
    """Score every word candidate per group, keyed by the group's table title."""
    tables: dict[str, list[dict[str, object]]] = {}
    for group, for_specs in GROUPS:
        grouped = _rankings_in_group(rankings, for_specs=for_specs)
        if not grouped:
            continue
        added_by_tokenizer = {
            tokenizer: _added_ms(grouped, tokenizer=tokenizer) for tokenizer in keywords.TOKENIZERS
        }
        rows = []
        for words in _word_candidates():
            scored = _default_rows(grouped, words)
            pooled = next(row for row in scored if row["set"] == "all" and row["field"] == group)
            added = added_by_tokenizer[words.tokenizer]
            verdict = (
                passes(scored, baseline, group=group) and added <= MAX_ADDED_MS
                if baseline is not None
                else None
            )
            rows.append(
                {
                    "rule": _word_label(words),
                    "tokenizer": words.tokenizer,
                    "combination": str(words.combination),
                    **{key: pooled[key] for key in (*COUNTS, "precision", "recall")},
                    "added_ms": round(added, 1),
                    "passes": verdict,
                }
            )
        tables[f"Words: {group}"] = rows
    return tables


def _sweep(rankings: list[Ranking]) -> list[dict[str, object]]:
    """Score the cutoff grid on one constant group, the fields or specs, and keep its frontier.

    For each false-hit count, keep the rule with the fewest misses, then the fewest
    wrong hits, and drop it when a rule with fewer false hits misses no more. What is
    left is the whole trade-off between misses and false hits.
    """
    if not rankings:
        return []
    # The group shares one word rule, so each grid point is scored as `search` would run it.
    words = fieldindex.default_cutoffs(rankings[0].field_dir).words
    best: dict[int, tuple[fieldindex.Cutoffs, Score]] = {}
    for max_distance, min_margin, min_drop, drop_window in product(
        SWEEP_DISTANCES, SWEEP_MARGINS, SWEEP_DROPS, SWEEP_WINDOWS
    ):
        rule = fieldindex.Cutoffs(
            max_distance=max_distance,
            min_margin=min_margin,
            min_drop=min_drop,
            drop_window=drop_window,
            words=words,
        )
        counts = score([(ranking.case, ranking.hits(rule)) for ranking in rankings])
        held = best.get(counts.false_hit)
        if held is None or (counts.miss, counts.wrong) < (held[1].miss, held[1].wrong):
            best[counts.false_hit] = (rule, counts)
    rows: list[dict[str, object]] = []
    fewest_misses = None
    for false_hits in sorted(best):
        rule, counts = best[false_hits]
        if fewest_misses is not None and counts.miss >= fewest_misses:
            continue
        fewest_misses = counts.miss
        rows.append({"rule": _label(rule), **_measures(counts)})
    return rows


def _label(cutoffs: fieldindex.Cutoffs) -> str:
    return (
        f"distance <= {cutoffs.max_distance:.2f}, margin >= {cutoffs.min_margin:.2f}"
        f" or drop >= {cutoffs.min_drop:.2f} in top {cutoffs.drop_window}"
    )


def _case_rows(rankings: list[Ranking]) -> list[dict[str, object]]:
    """Describe each case under the default cutoffs, for finding why a query missed."""
    rows = []
    for ranking in rankings:
        case, pages = ranking.case, ranking.pages
        first_answer = next(
            (rank for rank, page in enumerate(pages, start=1) if page.filename in case.answers),
            None,
        )
        rows.append(
            {
                **asdict(case),
                "answers": sorted(case.answers),
                "returned": ranking.hits(),
                "answer_rank": first_answer,
                "answer_distance": round(pages[first_answer - 1].distance, 3)
                if first_answer
                else None,
                "median_distance": round(statistics.median(page.distance for page in pages), 3)
                if pages
                else None,
            }
        )
    return rows


_HEADERS = {"answered": "ans", "unanswered": "none", "false_hit": "false", "median_ms": "ms"}


def _table(title: str, rows: list[dict[str, object]], columns: list[str]) -> Table:
    table = Table(title=title, box=None, pad_edge=False, header_style="bold", title_justify="left")
    for column in columns:
        table.add_column(
            _HEADERS.get(column, column),
            justify="left"
            if column in {"set", "field", "form", "rule", "tokenizer", "combination"}
            else "right",
            no_wrap=True,
        )
    for row in rows:
        table.add_row(*("-" if row[column] is None else str(row[column]) for column in columns))
    return table


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """Read the command line so a run defaults to the repository corpus.

    Args:
        argv: The arguments to parse. Defaults to `sys.argv[1:]`.

    Returns:
        argparse.Namespace: The fixture, vault, sweep, words, baseline, and json options.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "fixture",
        nargs="?",
        type=Path,
        default=BENCH_DIR / "fixture.toml",
        help="The fixture TOML.",
    )
    parser.add_argument(
        "--vault", type=Path, default=BENCH_DIR / "vault", help="The vault the fixture names."
    )
    parser.add_argument("--sweep", action="store_true", help="Also score the whole cutoff grid.")
    parser.add_argument(
        "--words", action="store_true", help="Also score every exact-word rule per group."
    )
    parser.add_argument(
        "--baseline",
        type=Path,
        help="A previous --json output whose defaults rows the --words passes column compares to.",
    )
    parser.add_argument("--json", action="store_true", help="Emit JSON instead of tables.")
    arguments = parser.parse_args(argv)
    if arguments.baseline and not arguments.words:
        parser.error("--baseline needs --words")
    return arguments


def load_baseline(path: Path) -> list[dict[str, object]]:
    """Read the `defaults` rows of an earlier `--json` run.

    Args:
        path: The earlier output.

    Returns:
        list[dict[str, object]]: Its `defaults` rows.

    Raises:
        BaselineError: If the file has no `defaults` list of rows.
    """
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))["defaults"]
    except (KeyError, TypeError, json.JSONDecodeError) as error:
        msg = f"{path} lacks a 'defaults' list of rows: {error!r}"
        raise BaselineError(msg) from error
    if not isinstance(rows, list):
        msg = f"{path} has 'defaults' of type {type(rows).__name__}; expected a list of rows"
        raise BaselineError(msg)
    return rows


def main() -> None:
    """Rank every fixture query once, then report each rule's counts."""
    arguments = parse_arguments()

    cases = load_cases(arguments.fixture.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="search-bench-") as scratch:
        copies = _copy_fields(arguments.vault, cases, Path(scratch))
        _check_answers(cases, copies)
        rankings = _rank_all(cases, copies, with_words=arguments.words)

        defaults = _default_rows(rankings)
        case_rows = _case_rows(rankings)
        baseline = load_baseline(arguments.baseline) if arguments.baseline else None
        word_tables = _word_rows(rankings, baseline) if arguments.words else {}
        # Each group shares one rule: `FIELD_CUTOFFS` for the fields, `SPECS_CUTOFFS` for specs.
        sweeps = (
            {
                f"Sweep: {group}": _sweep(_rankings_in_group(rankings, for_specs=for_specs))
                for group, for_specs in GROUPS
            }
            if arguments.sweep
            else {}
        )

    if arguments.json:
        emit_json(
            {"defaults": defaults, "sweeps": sweeps, "words": word_tables, "cases": case_rows}
        )
        return
    pp.console().print(
        _table("Defaults", defaults, ["set", "field", "form", *MEASURES, "median_ms"])
    )
    for title, rows in sweeps.items():
        if rows:
            pp.console().print()
            pp.console().print(_table(title, rows, ["rule", *MEASURES]))
    for title, rows in word_tables.items():
        pp.console().print()
        pp.console().print(
            _table(
                title,
                rows,
                ["rule", "tokenizer", "combination", *MEASURES, "added_ms", "passes"],
            )
        )


if __name__ == "__main__":
    main()
