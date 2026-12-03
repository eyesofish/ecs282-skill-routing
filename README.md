# ECS 282 — Skill Routing in Long Conversations

Does earlier conversation make it harder to retrieve the right skill from a
fixed library of 79,141 skills, and does query rewriting help? See the project
proposal for the research questions.

| Person | Owns |
|---|---|
| **A** (`sijia/dataset`) | Dataset, conversation histories, gold labels, evaluation metrics, analysis |
| **B** | BM25, multilingual E5, and hybrid (RRF) retrieval |
| **C** | Query Only / Fixed Window / Query Rewriting strategies, DeepSeek query rewriter, experiment runner |

This README describes the shared A/B/C project. Person A owns data and scoring,
Person B owns retrieval, and Person C owns input strategies and the Go runner.

The [Stage 1 runner review](docs/STAGE1_REVIEW.md) traces a Query Only BM25
case from input validation to scoring and documents which failures stop a batch.

The [15-case Query Only BM25 quickstart](specs/003-dev15-bm25-baseline/quickstart.md)
shows how to run C, compare its 300 ranked positions with B's Python output,
and score the predictions with A's strict evaluator in one command.

The [DeepSeek query-rewriting quickstart](specs/004-deepseek-bm25/quickstart.md)
uses two development histories for the same request. It checks that BM25
returns the same 20 IDs for each saved rewrite through both interfaces.

The [105-case BM25 development comparison](specs/005-fixed-window-bm25/quickstart.md)
runs Query Only, a 256-token Fixed Window, and Query Rewriting on the same
provisional cases. A teammate can replay the saved DeepSeek responses offline
and compare the three ordered rankings and strict scores case by case.

The [nine-run development comparison](specs/006-dev105-retrieval/quickstart.md)
runs those same inputs through BM25, multilingual E5 and RRF. It scores each
run with A's evaluator and checks every ranking against B's Python interface.

The [cohort runner](specs/007-cohort-runner/quickstart.md) takes an explicit
case file, shares one rewrite per case across all three retrievers, and produces
nine prediction files for A. Run the main and diagnostic cohorts separately.

---

## 1. What Is Ready and What Is Not

| Item | File(s) | Status |
|---|---|---|
| Skill library (79,141 skills) | `data/processed/candidates.jsonl` (built locally, see §2) | ✅ Ready |
| 5 integration cases (no history) | `data/stage1/dev_cases.jsonl` | ✅ Ready |
| 15 development cases (no history) | `data/stage2/dev_no_history_cases.jsonl` | ✅ Ready |
| 60 test cases (no history) | `data/stage2/test_no_history_cases.jsonl` | ✅ Ready |
| Task split (15 dev / 60 test) | `data/splits/dev_test_split.json` | ✅ Ready |
| Data formats (schemas + examples) | `contracts/v1/` | ✅ Ready |
| Evaluator (Hit@1, Hit@5, MRR@20, NDCG@10) | `src/evaluation/` | ✅ Ready |
| Analysis (paired comparisons across conditions and strategies) | `src/analysis/analyze_runs.py` | ✅ Ready (tested on synthetic runs; waits for real runs) |
| **Provisional** 105 dev cases with histories (15 tasks × 7 conditions) | `data/stage2/provisional/dev15_v3.3_cases.jsonl` | ⚠️ Ready for development only (see §4 and its README) |
| **420 test cases with histories** (60 tasks × 7 conditions) | `data/stage2/test_cases.jsonl` (+ `test_cases_manifest.json`) | ✅ Ready (frozen config v3.5; 64 histories are quality fallback; see `docs/formal_test_cases.md`) |
| 20 history-dependent diagnostic requests (rewritten requests only) | `data/stage2/history_dependent_requests.jsonl` | ✅ Requests written, verified, and reviewed (10 accepted, 10 revised) |
| **80 history-dependent diagnostic cases** (20 tasks × 4 conditions) | `data/stage2/test_dependent_cases.jsonl` (+ `test_dependent_cases_manifest.json`) | ✅ Ready (frozen config v3.5; 54 histories are quality fallback; report separately; see `docs/formal_test_cases.md`) |

The 420-case file has **exactly the same format** as the no-history
files. Code written against the no-history files works unchanged.

---

## 2. Setup (everyone)

```bash
git fetch origin
git checkout main
python -m pip install -r requirements-dev.txt
```

The skill library is about 657 MB and is **not stored in Git**. Build it once
from the pinned dataset release:

```bash
python scripts/data/prepare_eval_core.py
python scripts/data/verify_candidate_library.py
```

The first command downloads about 211 MB from Hugging Face
(`pipizhao/SkillRouter-Eval-Core`, pinned revision `20a03920…`) and writes
`data/processed/candidates.jsonl`. The second must print
`candidate library verification passed` and `records: 79141`.

---

## 3. For Person B — Retrieval

### Input: the skill library

`data/processed/candidates.jsonl` has one skill per line:

```json
{"skill_id": "gt/azure-bgp", "name": "...", "description": "...", "body": "..."}
```

| Field | Meaning |
|---|---|
| `skill_id` | Stable unique ID. **Return this exact string.** |
| `name`, `description` | Short metadata. The proposal indexes these. |
| `body` | Full skill text (long). Optional for indexing. |

Load it in Python:

```python
from examples.load_candidates import load_candidates   # run from the repo root

candidates = load_candidates("data/processed/candidates.jsonl")  # list of 79,141 dicts
```

`python examples/load_candidates.py` prints the count and the first record.

### What your retriever must return

For each query string, return a **ranked list of `skill_id`s, best first**:

- exactly the **top 20** (proposal 3.3: "We will retain the top 20 results";
  evaluation uses ranks 1–20);
- original IDs only, **no duplicates**;
- search the **whole** library of 79,141 skills for every method (BM25, E5,
  RRF);
- do **not** use the `gt/` prefix that some IDs have. It is a dataset naming
  artifact, not a relevance signal, and using it would leak the answer.

You never need the gold-label files (`*_gold.jsonl`). Do not read them.

The proposal's 256-token limit on retrieval input (measured with the E5
tokenizer) is applied to the query text that Person C sends you.

---

## 4. For Person C — Experiment Runner

### Input: case files

| File | Cases | Use it for |
|---|---|---|
| `data/stage1/dev_cases.jsonl` | 5 | First end-to-end integration test |
| `data/stage2/dev_no_history_cases.jsonl` | 15 | Prompt development for the rewriter (dev tasks only) |
| `data/stage2/provisional/dev15_v3.3_cases.jsonl` | 105 | **Provisional.** Build and debug Fixed Window and Query Rewriting on all 7 conditions now. Never report results on it |
| `data/stage2/test_no_history_cases.jsonl` | 60 | No History condition of the final experiment |
| `data/stage2/test_cases.jsonl` | 420 | Final experiment: No History + Related/Unrelated × 500/2,000/4,000 tokens |
| `data/stage2/test_dependent_cases.jsonl` | 80 | History-dependent diagnostic (reported separately): dependent request with No History + Related × 500/2,000/4,000 tokens |

Never tune prompts or settings on test cases.

The provisional file has exactly the final format, but its histories come from
a generator that is not final (Qwen2.5-3B, v3.3). Some user turns contain
prompt artifacts such as "Sure, here's a revised draft…". It will be replaced.
Details and known problems: `data/stage2/provisional/README.md`. Read only the
`*_cases.jsonl` file; the metadata and verification files are for Person A.

Each line is one case (`contracts/v1/case.schema.json`):

```json
{
  "schema_version": "1.0",
  "case_id": "3d-scan-calc__related-2000__v1",
  "task_id": "3d-scan-calc",
  "split": "dev",
  "condition_id": "related-2000",
  "current_request": "You need to calculate the mass of a 3D printed part...",
  "history": [
    {"role": "user", "content": "..."},
    {"role": "assistant", "content": "..."}
  ]
}
```

| Field | How to use it |
|---|---|
| `current_request` | The final user request. Query Only uses only this. |
| `history` | Earlier messages, oldest first. Always starts with `user` and ends with `assistant`; `[]` for No History. Fixed Window and Query Rewriting use it. |
| `case_id` | Key for your prediction. **Never put it into the query or a prompt.** |
| `task_id`, `split`, `condition_id` | For bookkeeping and analysis only. **Not model input.** |

`condition_id` values: `no-history`, `related-500`, `related-2000`,
`related-4000`, `unrelated-500`, `unrelated-2000`, `unrelated-4000`.

### Output: one prediction file per configuration

One JSONL file per (strategy, method) run, with **exactly one line per case**
in the input file (`contracts/v1/prediction.schema.json`):

```json
{"schema_version": "1.0", "run_id": "test-query_only-bm25-v1", "case_id": "3d-scan-calc__related-2000__v1",
 "strategy": "query_only", "method": "bm25", "status": "success",
 "ranked_skill_ids": ["skill/a", "skill/b", "..."]}
```

| Field | Allowed values |
|---|---|
| `strategy` | `query_only`, `fixed_window`, `query_rewriting` |
| `method` | `bm25`, `e5`, `rrf` |
| `status` | `success`, or `error` if the run failed for this case |
| `ranked_skill_ids` | Person B's ranking: **exactly 20** IDs, best first, no duplicates (`[]` for `error`). Any other length is scored as invalid |
| `run_id` | Any name, but the same for every line in the file |

If a case fails, still write a line, so the evaluator can count the failure
instead of silently dropping it:

```json
{"schema_version": "1.0", "run_id": "test-query_only-bm25-v1", "case_id": "...",
 "strategy": "query_only", "method": "bm25", "status": "error",
 "ranked_skill_ids": [], "error": "retriever timed out"}
```

Do not read the gold-label files. Send prediction files to Person A for scoring.

---

## 5. Scoring (Person A)

```bash
python -m src.evaluation.evaluate_predictions \
  --cases data/stage1/dev_cases.jsonl \
  --gold data/stage1/dev_gold.jsonl \
  --predictions PATH/TO/predictions.jsonl \
  --candidates data/processed/candidates.jsonl \
  --output reports/run_report.json
```

The evaluator rejects the whole run if any case is missing, duplicated,
unknown, or contains a skill ID that is not in the library. Failed cases are
reported, never silently averaged away. The output has per-case Hit@1, Hit@5,
MRR@20, and NDCG@10 plus averages. Details: `docs/evaluation.md`.

Person A then combines the reports of all runs on one case file into paired
comparisons (each condition vs. No History, Related vs. Unrelated, strategy vs.
strategy) with `src/analysis/analyze_runs.py`. Details: `docs/analysis.md`.

### First integration test (A + B + C)

1. C reads the 5 cases in `data/stage1/dev_cases.jsonl`.
2. C sends each `current_request` to B's BM25 (Query Only).
3. C writes 5 prediction lines (`strategy: query_only`, `method: bm25`).
4. A scores the file with the command above.

The goal is a complete, valid report. A low score is fine at this stage.

---

## 6. Status of Conversation Histories

Generator: Qwen2.5-3B-Instruct writes one short turn at a time from a fixed
skeleton and from facts copied from the task request. Every turn is
automatically checked and rewritten if it fails. Lengths are 500 / 2,000 /
4,000 Qwen tokens (±5%).

- v3.3 generated all 15 dev tasks (90 histories, 2026-11-18). Every automated
  check passes. These are the provisional cases in
  `data/stage2/provisional/`.
- Manual review still finds problems: prompt meta-talk in 13 of 90 histories,
  user turns that open with "Sure," or speak like the assistant, and occasional
  contradictions of task facts. So v3.3 is not the final generator.
- Next (at the end of the project): fix these issues (v3.4), add an API model
  backend (e.g. DeepSeek), compare models on the dev tasks, freeze the
  configuration, then generate the 420 test cases (about 7 hours on two T4s).

Details: `docs/history_generation.md` (method),
`docs/reviews/` (review records), `data/stage2/provisional/README.md`.

---

## 7. Repository Layout (Person A)

```text
contracts/v1/            Data formats shared by A, B, and C (+ examples/)
data/
  config/                Split policy, Stage 1 selection, history-generation config
  manifests/             Pinned dataset revision, file sizes, checksums
  processed/             candidates.jsonl (built locally, not in Git)
  raw/                   Downloaded source files (not in Git)
  splits/                15 dev / 60 test task split
  stage1/                5 integration cases + their gold labels
  stage2/                No History cases, gold labels, donor pairs, fact cards
    provisional/         Temporary dev cases with histories (v3.3), for development only
docs/                    Method, evaluation, Kaggle runbook
  reviews/               Review records of every generator run
examples/                load_candidates.py (for B), smoke predictions (test fixture)
notebooks/               Kaggle GPU notebooks: main pipeline (smoke test, formal
                         test run) and the 15-dev-task run on two T4s
prompts/history/v3/      Active history-generation prompt + skeleton
scripts/data/            Build and verify every data artifact
scripts/integration/     check_person_a_handoff.py (runs all Person A checks)
src/evaluation/          Metrics and evaluator
src/analysis/            Paired comparisons over evaluator reports
tests/                   Unit tests
PERSON_A_PROGRESS.md     Checklist and dated work log
```

## 8. Documentation

| Document | Read it if you want to… |
|---|---|
| `docs/evaluation.md` | understand the metrics and the strict validation rules |
| `docs/analysis.md` | combine run reports into the comparisons of the proposal |
| `data/README.md` | see how every data file is built and verified |
| `docs/history_generation.md` | understand how histories are generated |
| `docs/kaggle_history_runbook.md` | run history generation on Kaggle |
| `docs/history_dependent_requests.md` | understand the 20 history-dependent diagnostic requests |
| `docs/reviews/` | see what failed in each generator run and why, and review the dependent requests |
| `data/stage2/provisional/README.md` | know what the provisional dev cases are for and their known problems |
| `PERSON_A_PROGRESS.md` | see Person A's checklist and log |

## 9. Checks

```bash
python scripts/integration/check_person_a_handoff.py
```

This runs every Person A verification, all unit tests, and an evaluator smoke
run. It needs the locally built skill library from §2.

## 10. Person B retrieval

The `skill_retrieval` Python package provides `bm25`, `e5` and `rrf` over the
full 79,141-skill library. All three use the E5 tokenizer's 256-token query
budget, including `query: ` and special tokens. Index text is `name` plus
`description`; original skill IDs are preserved. RRF uses positive BM25
matches only, and keeps E5 zero/negative cosine candidates eligible by rank.

| Need | Document |
|---|---|
| Directory ownership and reading order | [Project guide](docs/PROJECT_GUIDE.md) |
| Install, prepare resources, build/reuse cache, retrieve and benchmark | [Retrieval usage](docs/retrieval-usage.md) |
| Python entry and current A/C integration status | [B handoff](docs/B_HANDOFF.md) |
| Fields, token budgets, sorting and cache identity | [Retrieval contract](docs/skill-retrieval.md) |
| Original full-pool dev Query Only metrics and latency | [Full results](docs/person-b-full-results.md) |
| RRF zero-score fix and Elasticsearch controlled comparison | [Issue #6](docs/issue6-rrf-comparison.md), [issue #7](docs/issue7-elasticsearch-comparison.md) |
| Independent B review of C's PR #13 and #14 | [Review record](docs/reviews/person-b-pr13-pr14-review.md) |
| Go E5/RRF, PR #16/#19 and startup diagnostics fix | [Dense/cohort review](docs/reviews/person-b-pr16-pr19-review.md) |

The complete 79,141 × 768 E5 cache was built, checked and reused in a fresh
process. Models, dependencies, candidate data and vector caches must be
prepared locally; they are not included in Git. Historical 15-dev metrics
are **Query Only development results**, not formal history/test experiments.
The 105-case C review uses provisional histories and is also development-only.

With local assets already prepared:

```sh
.venv/bin/python -B -m scripts.project_python -m examples.person_b_search \
  --method rrf --query 'Calculate mass from a mesh and material density'
```
