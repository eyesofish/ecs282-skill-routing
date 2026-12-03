# Formal Test Cases: What They Are, Who Uses Them, How

Delivery record for the Stage 2 test cases with conversation history
(Person A, 2026-11-26; dependent set 2026-11-27). Generation details and the freeze decision:
`docs/history_generation_freeze.md`.

## Status

| Set | File | Cases | Status |
|---|---|---|---|
| Main | `data/stage2/test_cases.jsonl` | 420 | **Ready.** Verified; use it now |
| History-dependent (diagnostic) | `data/stage2/test_dependent_cases.jsonl` (+ `test_dependent_cases_manifest.json`) | 80 | **Ready.** Verified; use it now (see "Dependent Set" below) |

## Main Set: What Is in the File

`data/stage2/test_cases.jsonl`, SHA-256
`a50b36d9b25dbd47463eb3151073a9fcad654ad9eb2707f19ce32634c70dc88b`.

- 60 test tasks × 7 conditions = 420 cases (one JSON object per line).
- Conditions (60 cases each): `no-history`, `related-500`, `related-2000`,
  `related-4000`, `unrelated-500`, `unrelated-2000`, `unrelated-4000`.
  The number is the history length in Qwen tokens (±5%).
- `related`: an earlier conversation about the same task. `unrelated`: an
  earlier conversation about a different task. `no-history`: the baseline.
- The final request (`current_request`) is the original task request in every
  condition. Only `history` changes.

Each line follows `contracts/v1/case.schema.json`:

```json
{
  "schema_version": "1.0",
  "case_id": "3d-scan-calc__related-2000__v1",
  "task_id": "3d-scan-calc",
  "split": "test",
  "condition_id": "related-2000",
  "current_request": "…the original task request…",
  "history": [
    {"role": "user", "content": "…"},
    {"role": "assistant", "content": "…"}
  ]
}
```

There are no answer fields. The gold labels stay in
`data/stage2/test_gold.jsonl` and are used only by the evaluator.

`data/stage2/test_cases_manifest.json` records the SHA-256, the counts, the
config (`history-generation-v3.5`, Qwen2.5-3B-Instruct at a pinned revision),
the verification result, and the `quality_fallback` case list (below).

## Who Uses It and How

| Person | Uses | Does |
|---|---|---|
| B (retrieval) | `current_request` and `history` of every case, and `data/processed/candidates.jsonl` | Builds the retriever input for each strategy (`query_only`, `fixed_window`, `query_rewriting`) and returns the top 20 skill IDs per case for each method (`bm25`, `e5`, `rrf`) |
| C (orchestration) | The whole case file | Runs every strategy × method over all 420 cases and writes one prediction file per run (`contracts/v1/prediction.schema.json`, keyed by `case_id`, 20 IDs or an error record) |
| A (evaluation) | Prediction files, `test_gold.jsonl` | Scores each run (`docs/evaluation.md`) and combines the reports (`docs/analysis.md`) |

Rules:

- Use the file as delivered. Do not edit, reorder, or drop cases. Check the
  SHA-256 before a run:

  ```powershell
  Get-FileHash data/stage2/test_cases.jsonl
  ```

- Every run must cover all 420 `case_id`s. A failed case gets an error record,
  not a missing line.
- These are **test** cases. Tune strategies and parameters on the dev cases
  only (`data/stage2/dev_no_history_cases.jsonl`), never on these.
- Do not read `test_gold.jsonl` in retrieval or orchestration code.

Load the cases in Python:

```python
import json

with open("data/stage2/test_cases.jsonl", encoding="utf-8") as f:
    cases = [json.loads(line) for line in f]
```

## Quality-Fallback Histories

64 of the 360 histories (17.8%, in 26 tasks) are **quality-fallback**
histories. The small generator could not pass every quality rule for them in
three retry rounds, so the least-bad draft was kept. They still meet every
hard rule: correct length, no answer leakage, English only, complete
sentences, and the same final request. They break at least one quality
preference. In most cases the generator copied a phrase from the task text,
used a task's own topic word that is normally banned ("routing" in a BGP task,
"retrieval" in a search task), or repeated an earlier message.

| Condition | Fallback histories |
|---|---|
| related-500 / 2000 / 4000 | 9 / 9 / 9 |
| unrelated-500 / 2000 / 4000 | 10 / 10 / 17 |

The case file does not mark them; the list is in
`test_cases_manifest.json` → `quality_fallback.case_ids`. Main results use all
420 cases. As a robustness check, the analysis also reports results without
these cases (and the matching task's other conditions if a paired comparison
needs it). A better generator may replace them later; that would be a new
`config_id` and a new file.

## Dependent Set

The history-dependent set (20 tasks whose final request leaves out details
that only the history gives; required by the proposal, sections 3.1, 4.2,
5.2) produced 9 of 60 histories in session 2. The small generator rarely
writes the long removed details word for word, and the details are a hard
rule. Fix (2026-11-26): in the fallback, a user turn that misses a detail
gets it appended verbatim ("For reference: ..."). Some user turns will read
as templated; retrieval still sees the details only in the history, which is
what the diagnostic measures. The set is regenerated in formal session 3 and
delivered as `data/stage2/test_dependent_cases.jsonl` after verification.
Session 3 (2026-11-27) produced 59 of 60; the last one
(`syzkaller-ppdev-syzlang`, 500 tokens, 11 details) did not fit its length
budget. The fallback now packs such details into fewer user turns, and that
one history was regenerated in a rerun of session 3 (the other 59 are
byte-for-byte unchanged).

**Delivered 2026-11-27:** `data/stage2/test_dependent_cases.jsonl`, 80 cases
(SHA-256 `adee55044bab2a2c378f6313272506fc2567feba25e11a386a005ae20ceab7f0`),
with `test_dependent_cases_manifest.json`.

| Condition | Cases |
|---|---|
| `dependent-no-history` | 20 (the dependent request with an empty history) |
| `dependent-related-500` / `-2000` / `-4000` | 20 / 20 / 20 |

- Same case format as the main set (`contracts/v1/case.schema.json`);
  `current_request` is the underspecified dependent request, and the removed
  details appear only in `history`.
- Verification: tokenizer recount (every history within ±5% of its
  target), every removed detail present in the history, 0 leakage flags, 0
  hard-rule failures, case schema and gold join OK.
- 54 of 60 histories are quality fallback (listed in the manifest); 50 of
  them have details appended verbatim ("For reference: ..."), so some user
  turns read as templated.
- **Use:** B and C run every strategy × method over these 80 cases as a
  separate run set (separate prediction files; do not mix with the 420 main
  cases). A scores them and reports them separately from the main results,
  as the proposal says. Like the main set, never tune on it.

## Person A Keeps

Metadata, checkpoints, logs, rejected drafts, and the full verification report
(`data/stage2/work/formal/`, not in Git), and the Kaggle session ZIPs. These
contain generation details and gold-name checks, so they are not given to B
or C.
