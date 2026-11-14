# Stage 1 Development Sample

This directory contains the minimal answer-free cases and separate gold labels
for the first Query Only + BM25 integration.

## Files

- `dev_cases.jsonl`: five model-safe no-history cases for Person C.
- `dev_gold.jsonl`: separate labels for Person A's evaluator; never model input.
- `manifest.json`: source revision, selection summary, counts, and SHA-256 hashes.

The five source tasks are fixed in
`data/config/stage1_dev_selection.json` and must remain in the future development
split. They include two single-core and three multi-core tasks, including one
`mixed` task that exercises the distinction between `core_gt_ids` and broader
graded relevance.

Generate the files from the pinned source data:

```powershell
python scripts/data/create_stage1_cases.py
```

Verify schemas, request fidelity, label separation, case uniqueness, label
coverage, and Hard-pool membership:

```powershell
python scripts/data/verify_stage1_cases.py
```

Expected summary:

```text
Stage 1 case/gold verification passed
cases: 5
gold records: 5
single-core tasks: 2
multi-core tasks: 3
candidate IDs checked: 79141
answer fields in cases: 0
requests identical to source: yes
```

The source benchmark includes relevance entries for skills that are absent from
some candidate tiers. Following the official evaluator, `dev_gold.jsonl` retains
only graded-relevance IDs found in the active Hard pool. Every `core_gt_id` is
required to exist in that pool; generation fails otherwise.
## Score a Prediction File

Run the included interface-only smoke predictions:

```powershell
python -m src.evaluation.evaluate_predictions `
  --cases data/stage1/dev_cases.jsonl `
  --gold data/stage1/dev_gold.jsonl `
  --predictions examples/stage1_smoke_predictions.jsonl `
  --candidates data/processed/candidates.jsonl `
  --output data/stage1/reports/smoke_report.json
```

See `docs/evaluation.md` for metrics, validation rules, error records, and the
incomplete-run policy. The smoke predictions are gold-derived interface fixtures,
not real BM25 predictions.
