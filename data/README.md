# Person A: Dataset, History, and Evaluation

This is the main README for Person A's part of the ECS 282 Skill Routing
project. It explains the current structure, ownership boundaries, how teammates
use the artifacts, and what each command produces.

**Working branch:** `sijia/dataset`

**Current milestone:** Person A Stage 1 Steps 1-8 and Stage 2 Step 10 are complete;
real BM25 integration is waiting for Persons B and C. The first two-task Stage 2
GPU pilot generated all 12 histories, and its strict verifier exposed one
answer-management phrase. Generation now rejects and retries the same leakage
rules before checkpoint acceptance; the corrected pilot and formal 360-history
run remain to be executed.

**Pinned dataset:** `pipizhao/SkillRouter-Eval-Core` at
`20a03920e7f08d76b67af367350d25ef4468198e`

**Candidate tier:** Hard, 79,141 unique skills

## Responsibilities

### Person A owns this part

- Downloading, pinning, validating, and preprocessing the benchmark data.
- Producing the shared Hard candidate library.
- Creating answer-free experiment cases and keeping gold labels separate.
- Later creating the full dev/test split and fixed conversation histories.
- Computing Hit@1, Hit@5, MRR@20, and graded NDCG@10.
- Detecting missing, failed, duplicate, invalid, and incomplete experiment runs.
- Analyzing the final experimental results.

### Person B consumes A's data

- Reads the shared candidate library.
- Builds BM25, E5, and RRF retrieval.
- Returns ordered, unique, original `skill_id` values.
- Does not read gold labels or generate histories.

### Person C consumes A's cases and returns predictions

- Reads answer-free cases.
- Implements Query Only, Fixed Window, and Query Rewriting.
- Calls Person B's retriever and saves prediction records keyed by `case_id`.
- Does not receive Person A's gold-label file.
- Owns the Go/Python orchestration and Qwen query rewriting.

## Current Project Structure

```text
ecs282-skill-routing/
├── contracts/v1/                    # Versioned A/B/C JSON Schemas
│   ├── candidate.schema.json         # A -> B candidate record
│   ├── case.schema.json              # A -> C answer-free case
│   ├── gold-label.schema.json        # A-only labels
│   ├── prediction.schema.json        # C -> A retrieval result
│   └── examples/                     # One valid example per schema
├── data/
│   ├── config/
│   │   ├── stage1_dev_selection.json # Fixed five-task Stage 1 selection
│   │   ├── dev_test_split_policy.json # Seed and stratification targets
│   │   └── history_generation_v1.json # Fixed model/token/length decisions
│   ├── manifests/
│   │   └── eval_core_hard.json       # Revision, counts, sizes, hashes
│   ├── raw/eval_core/                # Downloaded source data; Git-ignored
│   │   ├── tasks.jsonl               # 87 original tasks
│   │   ├── relevance.json            # Original labels/relevance
│   │   └── hard/*.jsonl.gz           # Ten Hard candidate shards
│   ├── processed/
│   │   └── candidates.jsonl          # 79,141 canonical candidates; ignored
│   ├── splits/
│   │   └── dev_test_split.json       # Fixed 15-dev/60-test task IDs
│   ├── stage2/
│   │   ├── dev_no_history_cases.jsonl # 15 dev pilot inputs
│   │   ├── dev_gold.jsonl             # Separate dev gold labels
│   │   ├── dev_unrelated_donors.json  # Fixed dev donor pairing
│   │   ├── test_no_history_cases.jsonl # 60 formal base inputs
│   │   ├── test_gold.jsonl            # Separate formal gold labels
│   │   ├── unrelated_donors.json      # Fixed test donor pairing
│   │   └── work/                       # Checkpoints; ignored
│   └── stage1/
│       ├── dev_cases.jsonl            # Five answer-free no-history cases
│       ├── dev_gold.jsonl             # Five separate gold records
│       ├── manifest.json              # Case/gold revision and hashes
│       └── reports/                   # Local evaluation reports; ignored
├── examples/
│   ├── load_candidates.py             # Person B loading example
│   └── stage1_smoke_predictions.jsonl # Gold-derived interface fixture
├── scripts/
│   ├── data/
│   │   ├── prepare_eval_core.py        # Download + build candidate library
│   │   ├── verify_candidate_library.py # Full candidate/source verification
│   │   ├── create_stage1_cases.py      # Generate cases + separate gold
│   │   ├── verify_stage1_cases.py      # Verify leakage/fidelity/IDs
│   │   ├── create_dev_test_split.py    # Fixed 15/60 task-level split
│   │   ├── verify_dev_test_split.py    # Split coverage and balance checks
│   │   ├── create_stage2_base.py       # Base cases/gold/donor mapping
│   │   ├── generate_histories.py       # Qwen batch + checkpoint/resume
│   │   ├── history_tokenization.py     # Qwen history length/shape check
│   │   ├── verify_history_generation_config.py # No-model config check
│   │   ├── verify_stage2_base.py       # Verify dev/test base artifacts
│   │   └── verify_stage2_histories.py  # Strict generated-history check
│   └── integration/
│       └── check_person_a_handoff.py   # Run every available A-side check
├── src/evaluation/
│   ├── metrics.py                      # Four retrieval metrics
│   └── evaluate_predictions.py         # Strict evaluation CLI
├── tests/                              # Contracts, generation, metrics, errors
├── docs/
│   ├── stage1_handoff.md               # Detailed A/B/C handoff procedure
│   ├── evaluation.md                   # Metric and failure-policy details
│   ├── history_generation.md           # Requirements vs A's design choices
│   └── kaggle_history_runbook.md       # Pilot/formal GPU instructions
├── notebooks/
│   └── stage2_history_generation_kaggle.ipynb # Kaggle GPU workflow
├── prompts/history/
│   ├── v1/                             # Retired whole-JSON prompts
│   └── v2/                             # Active four-message text prompts
├── requirements-kaggle.txt             # GPU environment; preserves Kaggle torch
├── requirements-history.txt            # Optional generation dependencies
└── PERSON_A_PROGRESS.md                 # Checklist and implementation log
```

## What Is Tracked in Git

Tracked:

- Scripts, schemas, examples, tests, documentation, and small manifests.
- The five small Stage 1 cases and their separate gold records.

Not tracked because they are large and reproducible:

- `data/raw/`: approximately 211 MB of compressed Hard shards plus metadata.
- `data/processed/candidates.jsonl`: approximately 657 MB uncompressed.
- `data/stage1/reports/`: generated local evaluation reports.

Teammates regenerate the ignored artifacts using the pinned preparation script.

## First-Time Setup

Run commands from the repository root.

Install the testing dependency:

```powershell
python -m pip install -r requirements-dev.txt
```

Download the pinned data and build the candidate library:

```powershell
python scripts/data/prepare_eval_core.py
```

This produces:

```text
data/raw/eval_core/manifest.json
data/raw/eval_core/tasks.jsonl
data/raw/eval_core/relevance.json
data/raw/eval_core/hard/*.jsonl.gz
data/processed/candidates.jsonl
data/manifests/eval_core_hard.json
```

Rebuild from already downloaded shards without using the network:

```powershell
python scripts/data/prepare_eval_core.py --skip-download
```

Expected candidate identity:

```text
records: 79141
unique skill IDs: 79141
sha256: c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357
```

## How Person B Uses This Code

Verify that the complete pinned candidate artifact is valid:

```powershell
python scripts/data/verify_candidate_library.py
```

Expected result includes:

```text
candidate library verification passed
records: 79141
unique skill IDs: 79141
tasks: 87
relevance entries: 87
verified source files: 13
```

Run the loading example:

```powershell
python examples/load_candidates.py
```

Or import it:

```python
from examples.load_candidates import load_candidates

candidates = load_candidates("data/processed/candidates.jsonl")
```

Person B receives a list of dictionaries with exactly:

```text
skill_id, name, description, body
```

Person B may decide which text fields to index, but must use this same candidate
pool for every retrieval method and return original IDs without duplicates.

## How Person C Uses This Code

Generate the tracked Stage 1 cases and separate labels from the pinned source:

```powershell
python scripts/data/create_stage1_cases.py
python scripts/data/verify_stage1_cases.py
```

Person C reads:

```text
data/stage1/dev_cases.jsonl
```

Each of the five records contains:

```text
schema_version, case_id, task_id, split, condition_id,
current_request, history
```

For Stage 1, `history` is empty and C sends `current_request` to B using Query
Only. C must not read or pass this file to the model together with
`data/stage1/dev_gold.jsonl`.

C writes one prediction per case using
`contracts/v1/prediction.schema.json`. A successful record looks like:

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

Person C's output is a prediction JSONL file ready for Person A's evaluator.

## How to Score a Prediction File

Given a prediction file from Person C:

```powershell
python -m src.evaluation.evaluate_predictions `
  --cases data/stage1/dev_cases.jsonl `
  --gold data/stage1/dev_gold.jsonl `
  --predictions PATH_TO_C_PREDICTIONS.jsonl `
  --candidates data/processed/candidates.jsonl `
  --output data/stage1/reports/stage1_bm25_report.json
```

The report contains:

- Run identity and completeness status.
- Expected, received, successful, failed, missing, invalid, and unexpected counts.
- Per-case Hit@1, Hit@5, MRR@20, and graded NDCG@10.
- Macro-average metrics for the complete run.
- Explicit validation errors.

The default strict mode does not aggregate an incomplete run. Missing or failed
predictions therefore cannot silently inflate the score.

## Smoke Test Versus Real Results

The tracked file `examples/stage1_smoke_predictions.jsonl` is constructed from
the gold labels. It intentionally scores 1.0 on every metric and only proves
that data formats and the evaluator connect correctly. It is not a BM25 result
and must not be reported as experimental performance.

Run it with:

```powershell
python -m src.evaluation.evaluate_predictions `
  --cases data/stage1/dev_cases.jsonl `
  --gold data/stage1/dev_gold.jsonl `
  --predictions examples/stage1_smoke_predictions.jsonl `
  --candidates data/processed/candidates.jsonl `
  --output data/stage1/reports/smoke_report.json
```

## Run Every Person A Check

```powershell
python scripts/integration/check_person_a_handoff.py
```

This command verifies the dataset, candidate library, cases, label separation,
the full task split, history-generation configuration, contracts, all automated
tests, and the evaluator smoke run. The current result is 30 passing tests and
a complete 5/5 smoke evaluation.

It does not run Person B's real BM25 module or Person C's Go runner. The real
team integration is complete only after C supplies actual BM25 predictions and
the evaluator accepts all five cases.

## Current Outputs

| Output | Consumer | What it provides |
|---|---|---|
| `data/processed/candidates.jsonl` | B | 79,141 searchable skills |
| `data/stage1/dev_cases.jsonl` | C | Five answer-free Query Only requests |
| `data/stage1/dev_gold.jsonl` | A only | Core IDs and Hard-pool graded relevance |
| `data/splits/dev_test_split.json` | Team | Fixed 15-dev/60-test task assignment |
| `data/stage2/dev_no_history_cases.jsonl` | A | 15 safe pilot inputs |
| `data/stage2/test_no_history_cases.jsonl` | A/C | 60 formal No History cases |
| `data/stage2/test_gold.jsonl` | A only | Separate gold for 60 test tasks |
| `data/stage2/unrelated_donors.json` | A | Fixed unrelated-topic pairing |
| C's prediction JSONL | A | Ordered retrieval results or explicit errors |
| Evaluation report JSON | Team | Validation counts and four retrieval metrics |

## History Generation Design

The proposal fixes Related/Unrelated histories at 500, 2,000, and 4,000 tokens.
It does not fix the history tokenizer or acceptable length tolerance. Person A's
versioned implementation uses the pinned Qwen2.5-3B-Instruct tokenizer and a
plus-or-minus 5% acceptance range. Only message `content` is counted; roles,
JSON formatting, and `current_request` are excluded.

Install the optional model dependencies only on a history-generation machine:

```powershell
python -m pip install -r requirements-history.txt
```

Validate one JSON history array after installation:

```powershell
python scripts/data/history_tokenization.py path/to/history.json --target 500
```

See `docs/history_generation.md` for the exact model revision, accepted ranges,
prompt paths, reproducibility rules, and the distinction from B's separate
256-token E5 retrieval limit.

The tracked Stage 2 base artifacts can be rebuilt and checked locally:

```powershell
python -m scripts.data.create_stage2_base
python -m scripts.data.create_stage2_base `
  --split-name dev `
  --cases data/stage2/dev_no_history_cases.jsonl `
  --gold data/stage2/dev_gold.jsonl `
  --donors data/stage2/dev_unrelated_donors.json `
  --manifest data/stage2/dev_base_manifest.json
python -m scripts.data.verify_stage2_base
```

Check the two-task dev pilot plan without loading a model:

```powershell
python -m scripts.data.generate_histories `
  --base-cases data/stage2/dev_no_history_cases.jsonl `
  --donors data/stage2/dev_unrelated_donors.json `
  --task-limit 2 `
  --dry-run
```

Actual generation uses
`notebooks/stage2_history_generation_kaggle.ipynb`. Follow
`docs/kaggle_history_runbook.md`; do not tune prompts on test histories. The
formal workflow uses three 20-task batches (offsets 0, 20, and 40), followed by
model-free finalization into the 420-case artifact. Before that formal run, the
two-task functional smoke test expands to the proposal's five-task/30-history
dev pilot; metadata records per-history latency and peak GPU allocation.

## Work Not Yet Included

- Real BM25 + Go runner integration.
- Kaggle dev pilot acceptance.
- The formal 420-case file, including 360 generated histories.
- Manual semantic quality review of the generated histories.
- Twenty history-dependent diagnostic requests.
- E5/RRF results, Qwen rewriting results, and final analysis.

See `PERSON_A_PROGRESS.md` for the detailed task checklist.

## Required Before Every Push

Before pushing any Person A changes, always:

1. Update this README if paths, interfaces, commands, outputs, ownership, status,
   or known limitations changed.
2. Update `PERSON_A_PROGRESS.md` checkboxes, date, blockers, and implementation
   log.
3. Run:

   ```powershell
   python scripts/integration/check_person_a_handoff.py
   ```

4. Run:

   ```powershell
   git diff --check
   git status --short --ignored
   ```

5. Confirm `data/raw/`, `data/processed/candidates.jsonl`, reports, caches, and
   other large/generated files remain ignored.
6. Review the staged diff and ensure no answer labels appear in case/model input
   artifacts.

This README is the source of truth for how teammates use Person A's work. It
must be updated in the same push whenever the public behavior changes.
