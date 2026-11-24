# Result Analysis

`src/analysis/analyze_runs.py` turns evaluator reports into the comparisons
planned in the proposal (sections 5.1 and 5.2). It reads only reports, the case
file, and the gold file. From the gold file it reads only the number of
relevant skills per task, which it uses to split single-label from multi-label
tasks.

## Workflow

1. Person C sends one prediction file per (strategy, method) run: up to
   3 × 3 = 9 files for one case file.
2. Person A scores each file with the evaluator (`docs/evaluation.md`):

   ```bash
   python -m src.evaluation.evaluate_predictions \
     --cases data/stage2/test_cases.jsonl --gold data/stage2/test_gold.jsonl \
     --predictions runs/test-query_only-bm25.jsonl \
     --candidates data/processed/candidates.jsonl \
     --output reports/test/query_only-bm25.json
   ```

3. Combine all reports for that case file:

   ```bash
   python -m src.analysis.analyze_runs \
     --reports reports/test/*.json \
     --cases data/stage2/test_cases.jsonl --gold data/stage2/test_gold.jsonl \
     --output-json reports/test/analysis.json \
     --output-md reports/test/analysis.md \
     --output-csv reports/test/per_case.csv
   ```

Run the analysis separately for the 420 main cases and the 80 dependent
cases (20 requests x `dependent-no-history` and `dependent-related-500/2000/4000`,
agreed with C in issue #11). The proposal reports the two sets separately, and
they have different case files. In the dependent file every history condition
is compared with `dependent-no-history`, the underspecified request without
history; each `versus_no_history` row names its baseline in
`baseline_condition_id`. A case file that mixes main and dependent conditions
is rejected, because it has no single baseline.

## What It Computes

| Section | Comparison | Paired on |
|---|---|---|
| `summary` | Mean Hit@1, Hit@5, MRR@20, NDCG@10 and failed cases per method, strategy, condition (also per label type) | — |
| `versus_no_history` | Each history condition minus No History, same run (RQ1) | task |
| `related_versus_unrelated` | Related minus Unrelated at the same length (RQ1) | task |
| `strategy_comparisons` | Query Rewriting − Query Only, Query Rewriting − Fixed Window, Fixed Window − Query Only, same method and condition (RQ2) | case |

Every comparison is given for all tasks, single-label tasks, and multi-label
tasks. The condition `all-history` first averages each task over all six
nonempty histories, so each task counts once.

For every difference the output gives the mean, a 95% bootstrap interval, and
wins/ties/losses over tasks. The interval resamples **tasks** with replacement
(10,000 samples, seed 282; both can be changed). Tasks are the independent
units: the seven conditions of one task are not independent samples. With
60 tasks (or 20 dependent requests) the intervals are wide; read them as a
measure of uncertainty, not as a significance test.

The length trend (500 → 2,000 → 4,000) can be read from the `summary` and
`versus_no_history` rows of each length.

## Incomplete Runs

By default the analysis refuses an incomplete report. Rerun the failed cases
first. For a diagnostic look only, score with `--incomplete-policy zero` and
pass `--allow-incomplete`; failed cases then count as zero and the run is
marked as incomplete in the output. The proposal's failure rate is reported per
run (`inputs.runs[].failed_cases`) and per condition (`summary[].failed`).

## Not Covered Here

- Latency, rewrite tokens, and Fixed Window truncation rates. These come from
  Person C's runner logs, not from prediction files.
- Qualitative error analysis (rewrites that drop constraints or adopt an
  unrelated earlier task). Use `--output-csv` to find the cases with the
  largest losses, then read their rewrites.
- Figures. The per-case CSV is the input for plots.

The tables in `reports/` are not in Git. Only final, agreed tables go into the
report.
