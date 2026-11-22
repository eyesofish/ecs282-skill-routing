# Data Reference (Person A)

How every data file in this directory is produced, what it contains, and how
it is verified. **Persons B and C: the main `README.md` (sections 3–4) is all
you need.** This file is the detailed reference for Person A.

- Dataset: `pipizhao/SkillRouter-Eval-Core`, revision
  `20a03920e7f08d76b67af367350d25ef4468198e`, Hard candidate tier
- Every command runs from the repository root.

## Files at a Glance

| File | Contents | Produced by | Verified by | In Git? |
|---|---|---|---|---|
| `raw/eval_core/` | Downloaded tasks, relevance labels, 10 Hard shards (~211 MB) | `scripts/data/prepare_eval_core.py` | `verify_candidate_library.py` | No |
| `processed/candidates.jsonl` | 79,141 skills: `skill_id, name, description, body` (~657 MB) | `prepare_eval_core.py` | `verify_candidate_library.py` | No |
| `manifests/eval_core_hard.json` | Revision, file sizes, record counts, SHA-256 | `prepare_eval_core.py` | `verify_candidate_library.py` | Yes |
| `config/stage1_dev_selection.json` | The 5 fixed Stage 1 integration tasks | hand-written | `verify_stage1_cases.py` | Yes |
| `stage1/dev_cases.jsonl` | 5 no-history integration cases | `create_stage1_cases.py` | `verify_stage1_cases.py` | Yes |
| `stage1/dev_gold.jsonl` | Gold labels for those 5 cases | `create_stage1_cases.py` | `verify_stage1_cases.py` | Yes |
| `config/dev_test_split_policy.json` | Split seed (282) and strata targets | hand-written | `verify_dev_test_split.py` | Yes |
| `splits/dev_test_split.json` | 15 dev / 60 test task IDs | `create_dev_test_split.py` | `verify_dev_test_split.py` | Yes |
| `stage2/{dev,test}_no_history_cases.jsonl` | 15 / 60 no-history cases | `create_stage2_base.py` | `verify_stage2_base.py` | Yes |
| `stage2/{dev,test}_gold.jsonl` | Gold labels for those tasks | `create_stage2_base.py` | `verify_stage2_base.py` | Yes |
| `stage2/{dev_,}unrelated_donors.json` | Fixed donor task for every Unrelated history | `create_stage2_base.py` | `verify_stage2_base.py` | Yes |
| `stage2/{dev,test}_fact_cards.jsonl` | Request-only facts used to write histories | `create_fact_cards.py` | `verify_stage2_base.py` | Yes |
| `config/history_generation_v1.json` | Active history-generation config (`history-generation-v3.3`) | hand-written | `verify_history_generation_config.py` | Yes |
| `stage2/provisional/dev15_v3.3_*` | **Provisional** 105 dev cases with histories, metadata, verification report (development only; see its README) | `notebooks/stage2_dev15_two_gpu_kaggle.ipynb` | Kaggle verifier report | Yes |
| `config/history_dependent_selection.json` | Selection policy for the 20 dependent requests | hand-written | `verify_history_dependent_requests.py` | Yes |
| `stage2/history_dependent_requests.jsonl` | 20 history-dependent requests: rewritten request, removed details, blocked terms, review status (see `docs/history_dependent_requests.md`) | hand-written | `verify_history_dependent_requests.py` | Yes |
| `stage2/test_cases.jsonl` *(coming)* | 420 test cases with histories | `generate_histories.py` (Kaggle) | `verify_stage2_histories.py` | Yes, after acceptance |
| `stage2/history_metadata.jsonl` *(coming)* | Lengths, model, prompt version, timing (Person A only) | `generate_histories.py` | `verify_stage2_histories.py` | Yes, after acceptance |
| `stage2/work/` | Generation checkpoints | `generate_histories.py` | — | No |

## Rules That Keep the Experiment Valid

- **Gold labels are never model input.** Case files contain no answer fields.
  Gold files are read only by the evaluator.
- **Requests are copied unchanged** from the benchmark. The verifiers compare
  them with the source.
- **Gold labels keep only IDs that exist in the Hard pool**, following the
  official evaluator. Every `core_gt_id` must exist in the pool.
- **The split is fixed.** Every variant of a task (any history condition)
  stays in that task's split. Nothing is tuned on test tasks.
- **Fact cards contain only text copied from the task's own request.** They
  never contain skill text or labels. Every fact is checked word for word.

## Rebuilding Everything

```bash
python scripts/data/prepare_eval_core.py                 # add --skip-download to rebuild offline
python scripts/data/create_stage1_cases.py
python scripts/data/create_dev_test_split.py
python -m scripts.data.create_stage2_base                 # test split (default)
python -m scripts.data.create_stage2_base --split-name dev \
  --cases data/stage2/dev_no_history_cases.jsonl \
  --gold data/stage2/dev_gold.jsonl \
  --donors data/stage2/dev_unrelated_donors.json \
  --manifest data/stage2/dev_base_manifest.json
python -m scripts.data.create_fact_cards
```

All outputs are deterministic, so rebuilding should not change any tracked
file. Do not regenerate the split with a different seed or policy.

## Verifying Everything

```bash
python scripts/integration/check_person_a_handoff.py
```

The Stage 1 and Stage 2 base verifiers rebuild the expected cases and gold
labels from the pinned source and the fixed selection or split, and require
the tracked files to match exactly (line order may differ). They also check
that every `case_id` is `<task_id>__<condition_id>__v1`.

This runs, in order: candidate library, Stage 1 cases and gold, split,
history config, Stage 2 base artifacts (including fact cards), the 20
dependent requests, all unit tests,
and an evaluator smoke run. Expected candidate library identity:

```text
records: 79141   unique skill IDs: 79141
sha256: c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357
```

`examples/stage1_smoke_predictions.jsonl` is built from the gold labels and
scores 1.0 on purpose. It only tests the interface. Never report it as a result.

## Conversation Histories

How histories are generated: `docs/history_generation.md`. How to run it on a
Kaggle GPU: `docs/kaggle_history_runbook.md`. Review records: `docs/reviews/`.
Provisional dev cases and their known problems:
`stage2/provisional/README.md`.

Package the files Kaggle needs:

```bash
python -m scripts.data.build_kaggle_bundle   # writes kaggle_stage2_bundle.zip (not in Git)
```

## Before Every Push

1. Run `python scripts/integration/check_person_a_handoff.py` (must pass).
2. Update `PERSON_A_PROGRESS.md` (checkboxes and a dated log entry).
3. If paths, formats, or commands changed, update the main `README.md` and
   this file.
4. Run `git status --short --ignored` and confirm that `data/raw/`,
   `data/processed/*.jsonl`, `data/stage2/work/`, `reports/`, and the Kaggle
   bundle stay ignored.
5. Check the staged diff: no answer fields in any case file.
