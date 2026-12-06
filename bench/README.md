# Search benchmark corpus

This folder holds the corpus that `scripts/search_bench.py` measures. The corpus is a vault of invented projects. It contains no real data.

## Run the benchmark

Run the benchmark against the corpus in this folder:

```bash
uv run python scripts/search_bench.py [--sweep] [--json]
```

The script reads `bench/fixture.toml` and `bench/vault`. It never reads the configured vault.

The first run downloads the embedding model, about 520MB. A run takes several minutes. The test suite never runs the benchmark.

## Run a private fixture

To run a fixture that names pages in another vault, pass both paths:

```bash
uv run python scripts/search_bench.py FIXTURE --vault VAULT
```

## Measurements

This measurement is the baseline for the search thresholds in `src/sessionmemory/lib/fieldindex.py`: it scores their current values, and a change to them is judged against it. The run used the `nomic-embed-text-v1.5` embedding model on 2026-12-06, with all 220 cases in `bench/fixture.toml`.

The search used these rules:

| Constant | Value |
| --- | --- |
| `FIELD_CUTOFFS` | `max_distance=0.45, min_margin=0.17, min_drop=0.05, drop_window=5` |
| `SPECS_CUTOFFS` | `max_distance=0.42, min_margin=0.19, min_drop=0.02, drop_window=11` |
| `MIN_BACKGROUND_PAGES` | `8` |
| `FALLBACK_BACKGROUND` | `0.49` |

The table gives the result for each set and field. Each row pools the query forms of its cases: keywords, question, and identifier. Set A asks learnings and logs, set B asks specs, set C asks for an exact identifier, and set D has its answer past byte 8192 of a log or in the body of a spec.

| Set | Field | Answered | Unanswered | Misses | False hits | Wrong | First | Precision | Recall |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | learnings | 41 | 18 | 24 | 0 | 5 | 17 | 0.77 | 0.41 |
| A | logs | 24 | 17 | 14 | 1 | 3 | 10 | 0.77 | 0.42 |
| B | specs | 32 | 18 | 4 | 15 | 62 | 25 | 0.33 | 0.88 |
| C | learnings | 9 | 5 | 2 | 3 | 3 | 7 | 0.70 | 0.78 |
| C | logs | 10 | 1 | 4 | 0 | 1 | 6 | 0.86 | 0.60 |
| C | specs | 9 | 6 | 4 | 5 | 22 | 4 | 0.19 | 0.56 |
| D | logs | 12 | 6 | 4 | 2 | 7 | 8 | 0.53 | 0.67 |
| D | specs | 7 | 5 | 1 | 4 | 23 | 4 | 0.21 | 0.86 |
| All | learnings and logs | 96 | 47 | 48 | 6 | 19 | 48 | 0.72 | 0.50 |
| All | specs | 48 | 29 | 9 | 24 | 107 | 33 | 0.28 | 0.81 |
| All | all | 144 | 76 | 57 | 30 | 126 | 81 | 0.41 | 0.60 |

The columns count these results:

- Answered and Unanswered: the cases with answers and the cases without answers.
- Misses: answered cases that return no answer.
- False hits: unanswered cases that return a result.
- Wrong: every returned result that is not an answer.
- First: answered cases whose top result is an answer.
- Precision: the answers returned, divided by all results returned.
- Recall: the answered cases that return at least one answer, divided by all answered cases.

A rule that `--sweep` finds with fewer misses and false hits can still show more wrong results beside the correct answers. Judge a rule by its precision as well as by its misses and false hits. A change to a threshold must not lower the precision in any row of the table.
