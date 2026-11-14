# Stage 1 Team Handoff

This guide describes the first Query Only + BM25 integration boundary. Person A
has completed the data and evaluation side; the real team integration remains
pending until Persons B and C provide their modules.

## Pinned Dataset

```text
Repository: pipizhao/SkillRouter-Eval-Core
Revision:   20a03920e7f08d76b67af367350d25ef4468198e
Tier:       Hard
Candidates: 79,141 unique skill IDs
```

The raw 211 MB of compressed shards and generated 657 MB candidate JSONL are
ignored by Git. Each teammate should reproduce them locally:

```powershell
python scripts/data/prepare_eval_core.py
python scripts/data/verify_candidate_library.py
```

## A to B: Candidate Library

Generated file:

```text
data/processed/candidates.jsonl
```

Each line contains exactly:

```json
{
  "skill_id": "original/stable-id",
  "name": "Skill name",
  "description": "Short description",
  "body": "Full skill text"
}
```

Person B may choose which text fields BM25 indexes, but must return the original
`skill_id` values without duplicates. The candidate pool must not be changed per
retrieval method, and the `gt/` prefix must not be used as a relevance feature.

Loading example:

```powershell
python examples/load_candidates.py
```

Reusable Python API:

```python
from examples.load_candidates import load_candidates

candidates = load_candidates("data/processed/candidates.jsonl")
```

## A to C: Answer-Free Cases

Tracked file:

```text
data/stage1/dev_cases.jsonl
```

There are five no-history dev cases. Person C reads `current_request` and does
not place `case_id`, `task_id`, or other management fields into the model/query
text. For Stage 1, `history` is always empty and the strategy is Query Only.

The separate file `data/stage1/dev_gold.jsonl` is private evaluation input. It
must not be provided to the query strategy, retrieval code, or model prompt.

## C to A: Prediction File

Person C writes one JSONL record per expected `case_id`:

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

All five records in the file must use the same `run_id`, `strategy`, and
`method`. An error record uses `status: "error"`, an empty ranking, and a
nonempty `error` message.

Full schema: `contracts/v1/prediction.schema.json`.

## A Scores the Run

```powershell
python -m src.evaluation.evaluate_predictions `
  --cases data/stage1/dev_cases.jsonl `
  --gold data/stage1/dev_gold.jsonl `
  --predictions PATH_TO_C_PREDICTIONS.jsonl `
  --candidates data/processed/candidates.jsonl `
  --output data/stage1/reports/stage1_bm25_report.json
```

The default strict policy returns a nonzero exit code and does not aggregate if
any case is missing, failed, duplicated, invalid, or contains unknown IDs.

## Person A Readiness Check

Run all Person A boundary checks in one command:

```powershell
python scripts/integration/check_person_a_handoff.py
```

This validates the candidate pool, cases, labels, contracts, evaluator tests,
and a gold-derived smoke prediction file. It does not run BM25 or C's Go runner.

## Definition of the Real First Integration

The real team integration is complete only when:

1. C reads all five answer-free cases.
2. C sends each original request to B's actual BM25 entry point.
3. B returns ordered, unique IDs from the pinned Hard pool.
4. C writes five prediction records matching the v1 contract.
5. A's evaluator accepts the file and produces a complete report.

Retrieval accuracy may be low during this first connection test. Completeness,
valid IDs, stable formats, and an auditable report are the acceptance criteria.
