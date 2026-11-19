# Retrieval Evaluation

The evaluator scores one retrieval run against answer-free cases and separately
stored gold labels. Predictions are joined by `case_id`; gold labels are joined
from each case's `task_id`.

## Metrics

The implementation matches the SkillRouter metric definitions while using this
project's proposal cutoffs:

- `Hit@1`: 1 when at least one core gold skill appears at rank 1.
- `Hit@5`: 1 when at least one core gold skill appears in the first 5.
- `MRR@20`: reciprocal rank of the first core gold skill in the first 20.
- `NDCG@10`: linear graded relevance discounted by `log2(rank + 1)`.

Metric implementation: `src/evaluation/metrics.py`.

## Run the Stage 1 Smoke Evaluation

From the repository root:

```powershell
python -m src.evaluation.evaluate_predictions `
  --cases data/stage1/dev_cases.jsonl `
  --gold data/stage1/dev_gold.jsonl `
  --predictions examples/stage1_smoke_predictions.jsonl `
  --candidates data/processed/candidates.jsonl `
  --output data/stage1/reports/smoke_report.json
```

The smoke predictions were constructed from the gold file and intentionally
score 1.0 on every metric. They verify interfaces and evaluation behavior only;
they are not BM25 results and must not be reported as experimental accuracy.

## Expected Prediction Format

Each JSONL line must match `contracts/v1/prediction.schema.json`:

```json
{
  "schema_version": "1.0",
  "run_id": "stage1-bm25-v1",
  "case_id": "3d-scan-calc__no-history__v1",
  "strategy": "query_only",
  "method": "bm25",
  "status": "success",
  "ranked_skill_ids": ["skill/a", "skill/b"]
}
```

An error record must have an empty ranking and a nonempty error message:

```json
{
  "schema_version": "1.0",
  "run_id": "stage1-bm25-v1",
  "case_id": "3d-scan-calc__no-history__v1",
  "strategy": "query_only",
  "method": "bm25",
  "status": "error",
  "ranked_skill_ids": [],
  "error": "retrieval process exited with code 1"
}
```

One prediction file represents one `run_id`/`strategy`/`method` configuration.

## Validation and Incomplete Runs

Before scoring, the evaluator checks:

- every expected `case_id` appears exactly once;
- no unexpected cases are present;
- successful rankings are nonempty;
- returned IDs exist in the candidate pool;
- returned IDs are unique and ordered;
- error records contain explicit messages;
- all records in the file describe one run configuration;
- every case has valid, pool-compatible gold labels.

The default `--incomplete-policy error` does not aggregate an incomplete run and
returns a nonzero exit code. This prevents missing or failed cases from silently
inflating accuracy.

For diagnostic analysis only, use:

```powershell
--incomplete-policy zero
```

That mode assigns zero metrics to missing, failed, or invalid expected cases.
The report still sets `complete` to `false` and records every failure.

## Output

The JSON report contains:

- run identity;
- completeness status and policy;
- expected, received, successful, failed, missing, invalid, and unexpected counts;
- per-case status and metrics;
- macro-average metrics over the expected cases;
- global validation errors.

To compare runs (conditions, strategies, methods), combine their reports with
`src/analysis/analyze_runs.py`; see `docs/analysis.md`.
