# Search benchmark corpus

This folder holds the corpus that `scripts/search_bench.py` measures. The corpus is a vault of invented projects. It contains no real data.

## Run the benchmark

Run the benchmark against the corpus in this folder:

```bash
uv run python scripts/search_bench.py [--sweep] [--words [--baseline FILE]] [--json]
```

The script reads `bench/fixture.toml` and `bench/vault`. It never reads the configured vault.

The `--words` option also scores each exact-word rule, tokenizer, and combination for each group: learnings and logs, and specs. The `--baseline FILE` option takes the output of an earlier `--json` run and fills the `passes` column, which shows whether a rule meets the acceptance bar against that run. You must use `--baseline` together with `--words`.

The first run downloads the embedding model, about 520MB. A run takes several minutes. The test suite never runs the benchmark.

## Run a private fixture

To run a fixture that names pages in another vault, pass both paths:

```bash
uv run python scripts/search_bench.py FIXTURE --vault VAULT
```

## Measurements

This measurement is the baseline for the search thresholds in `src/sessionmemory/lib/fieldindex.py`: it scores their current values, and a change to them is judged against it. The run used the `nomic-embed-text-v1.5` embedding model on 2026-12-08, with all 272 cases in `bench/fixture.toml`.

Search also admits a page that holds the query's exact words. Against the vector rule alone, this cut the misses in learnings and logs from 83 to 41 and in specs from 9 to 5. It removed every miss in set C except one log, and it added no false hit and lowered no row's precision. The word match adds about 4 to 5 ms to a search.

The search used these rules:

| Constant | Value |
| --- | --- |
| `FIELD_CUTOFFS` | `max_distance=0.45, min_margin=0.17, min_drop=0.05, drop_window=5` |
| `FIELD_CUTOFFS.words` | `rule=rare-term, max_pages=2, combination=union, requires_identifier_term=True` |
| `SPECS_CUTOFFS` | `max_distance=0.42, min_margin=0.19, min_drop=0.02, drop_window=11` |
| `SPECS_CUTOFFS.words` | `rule=all-terms, combination=union, requires_identifier_term=True` |
| `MIN_BACKGROUND_PAGES` | `8` |
| `FALLBACK_BACKGROUND` | `0.49` |

The table gives the result for each set and field. Each row pools the query forms of its cases: keywords, question, and identifier. Set A asks learnings and logs, set B asks specs, set C asks for an exact identifier, and set D has its answer past byte 8192 of a log or in the body of a spec.

| Set | Field | Answered | Unanswered | Misses | False hits | Wrong | First | Precision | Recall |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | learnings | 41 | 18 | 23 | 0 | 5 | 17 | 0.78 | 0.44 |
| A | logs | 24 | 17 | 14 | 1 | 3 | 10 | 0.77 | 0.42 |
| B | specs | 32 | 18 | 4 | 15 | 62 | 26 | 0.33 | 0.88 |
| C | learnings | 32 | 5 | 0 | 3 | 6 | 32 | 0.84 | 1.00 |
| C | logs | 34 | 6 | 1 | 0 | 6 | 33 | 0.85 | 0.97 |
| C | specs | 9 | 6 | 0 | 5 | 22 | 9 | 0.29 | 1.00 |
| D | logs | 12 | 6 | 3 | 2 | 7 | 9 | 0.56 | 0.75 |
| D | specs | 7 | 5 | 1 | 4 | 23 | 4 | 0.21 | 0.86 |
| All | learnings and logs | 143 | 52 | 41 | 6 | 27 | 101 | 0.79 | 0.71 |
| All | specs | 48 | 29 | 5 | 24 | 107 | 39 | 0.30 | 0.90 |
| All | all | 191 | 81 | 46 | 30 | 134 | 140 | 0.52 | 0.76 |

The columns count these results:

- Answered and Unanswered: the cases with answers and the cases without answers.
- Misses: answered cases that return no answer.
- False hits: unanswered cases that return a result.
- Wrong: every returned result that is not an answer.
- First: answered cases whose top result is an answer.
- Precision: the answers returned, divided by all results returned.
- Recall: the answered cases that return at least one answer, divided by all answered cases.

A rule that `--sweep` finds with fewer misses and false hits can still show more wrong results beside the correct answers. Judge a rule by its precision as well as by its misses and false hits. A change to a threshold must not lower the precision in any row of the table.
