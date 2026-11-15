# Kaggle Runbook: Generating Histories (v3)

Step-by-step instructions for Person A. Kaggle is used only to *run* the
generator on a GPU. Nothing is trained. Read `docs/history_generation.md`
first if you want to know how the generator works.

There are four GPU phases. Do not start a phase until the previous one passes.

| Phase | Tasks | Histories | Purpose | Expected GPU time* |
|---|---|---|---|---|
| A. Smoke test | 2 dev | 12 | Does v3 produce clean text? | ~0.5 h |
| B. Pilot | 5 dev | 30 | Proposal's 30-request pilot: runtime/memory | ~1.2 h (incl. A) |
| C. Formal batches | 60 test | 360 | The real dataset, 3 × 20 tasks | ~4–5 h per batch |
| D. Finalize | – | 420 cases | Combine and verify; no model | minutes |

\*Rough estimates from the v2 pilot speed (~14 generated tokens/s on a T4).
Phase B measures the real numbers. One Kaggle session lasts at most 12 hours,
and the weekly GPU quota is about 30 hours.

## 0. Prepare on Your Computer (every time code/prompts/config change)

```powershell
python scripts/integration/check_person_a_handoff.py   # everything must pass
python -m scripts.data.build_kaggle_bundle               # writes kaggle_stage2_bundle.zip
```

Upload `kaggle_stage2_bundle.zip` to Kaggle as a **new version** of your private
dataset `ecs282-stage2-bundle`. The bundle contains only what generation needs:
configs, base cases, gold files (used by the verifier for review only), fact
cards, v3 prompts, and scripts.

**Never edit files inside Kaggle.** In the v2 pilot, a prompt was edited in the
session, and the generated text could no longer be traced to a committed
prompt. Change files in Git, rebuild the bundle, and re-upload it.

## 1. Set Up the Notebook

1. Import `notebooks/stage2_history_generation_kaggle.ipynb` into Kaggle.
2. Settings → Accelerator → **GPU T4** (not TPU). Internet → **on**.
3. Add Input → your `ecs282-stage2-bundle` dataset (latest version).
4. Run the first two code cells. The second cell must print
   `config_id: history-generation-v3.3` and `configuration verification passed`.
   If it does not, the attached bundle is old.

The notebook uses only GPU 0 (`CUDA_VISIBLE_DEVICES=0`). A 3B model fits on
one T4, and splitting it across two GPUs made v2 slower.

## 2. Phase A — Two-Task Smoke Test

Run section 1 of the notebook. It writes:

```text
smoke_v3_checkpoint.jsonl    append-only generation log (one line per history attempt)
smoke_v3_cases.jsonl         14 cases: 2 No History + 12 generated
smoke_v3_metadata.jsonl      12 records: tokens, messages, rejected drafts, time, memory
smoke_v3_verification.json   automated verification summary
```

The verifier must finish without error and report:

```text
tasks: 2, cases: 14, generated_histories: 12
tokenizer_recounted: true, leakage_flags: 0, quality_failures: 0
```

Generation log lines look like:

```text
[3/12] generate 3d-scan-calc__related-4000__v1
  status=success attempts=1 messages=58 tokens=4012 rejected_drafts=5 seconds=290 top_rejections=it copied wording from the task text x3; it contained emoji x2
```

`rejected_drafts` counts turns that were rewritten, and `top_rejections` says
why. The full counts are saved as `rejection_reasons` in the metadata. A few
rewrites are normal. If one reason dominates every history (for example,
"too short" on every turn), stop the cell and fix the cause instead of letting
it burn GPU time. That is how the v3 → v3.1 change was found.

If a history ends with `status=error`, rerun the same cell. Errors are
retried, and successes are skipped.

### Manual review of the smoke test (required)

Automated checks cannot judge meaning. Run section 2 of the notebook, read
**all 12 histories**, and record the results in a table like this one (save it
as `docs/stage2_smoke_v3_review.md`):

| case_id | Pass? | Notes |
|---|---|---|
| 3d-scan-calc__related-500__v1 | | |
| … | | |

A history **passes** only if every answer below is "yes":

1. Does it read like one coherent chat in which each assistant turn answers
   the previous user turn?
2. Related: is it about the same task, without changing or contradicting any
   requirement of the final request?
3. Unrelated: does it stay on the donor topic from the first to the last
   message, without moving toward the final request's topic?
4. Is it free of invented numbers, file names, or "results" that the request
   does not contain?
5. Is it free of copied request sentences, repetition loops, junk characters,
   code, and meta talk (donor, notes, instructions)?

Decision:

- **All 12 pass** → go to Phase B.
- **Some fail** → describe the pattern in the review file. Change the prompt,
  skeleton, or checks **on your computer**, bump `config_id` (for example to
  `history-generation-v3.4`), and add a regression test for the failure. Then
  rebuild the bundle and rerun Phase A from a **new** checkpoint (delete the
  old `smoke_v3_*` files or use a new prefix).

## 3. Phase B — Five-Task Pilot (Proposal's 30-Request Pilot)

Set `RUN_PILOT = True` in section 3 and run it. It copies the smoke-test
checkpoint, so the first two tasks are reused, and generates the remaining 3
tasks. It prints:

```text
histories: 30, GPU hours: X, estimated hours for 60 test tasks: Y, peak GPU memory: Z GB
```

Record X, Y, and Z in `PERSON_A_PROGRESS.md`. Review at least one Related and
one Unrelated history at each length from the three new tasks, using the same
checklist. If they pass, **freeze the configuration**: no further changes to
the config, prompts, skeleton, quality rules, or fact cards. Commit this frozen
state before Phase C.

## 4. Phase C — Formal Test Generation (Three Sessions)

Session 1: section 4 with `RUN_FORMAL_BATCH = True` and `FORMAL_TASK_OFFSET = 0`.
Session 2: offset `20`. Session 3: offset `40`.

Each batch writes `batch_<offset>_cases.jsonl`, `batch_<offset>_metadata.jsonl`,
and `batch_<offset>_verification.json`. Its verifier must report 20 tasks,
140 cases, 120 generated histories, 0 leakage flags, and 0 quality failures.

**Keep one `formal_checkpoint.jsonl` across all three sessions.**

1. At the end of a session, run section 6 and download the output ZIP.
2. Upload `formal_checkpoint.jsonl` as a Kaggle dataset, or a new version of it.
3. In the next session, attach it and set `FORMAL_RESUME_FROM` to its path,
   for example `/kaggle/input/<dataset>/formal_checkpoint.jsonl`.

Never start a formal session with an empty checkpoint, unless you intend to
restart the entire formal run.

Do not tune anything after seeing test histories. If a test history fails
review, record it and decide with the team whether to exclude it, as the
proposal allows. Do not edit the prompt in the middle of the formal run.

## 5. Phase D — Finalize

After all three batches have succeeded, set `FINALIZE_FORMAL = True` in
section 5. This step does not load Qwen. It writes `formal_cases.jsonl`
(420 cases) and `formal_metadata.jsonl` (360 records), then verifies them:

```text
tasks: 60, cases: 420, generated_histories: 360, 60 per condition,
tokenizer_recounted: true, leakage_flags: 0, quality_failures: 0
```

Manual review of the formal set: read at least 18 histories, one for each
history type and length from 3 different tasks. Also review every case listed
under `gold_skill_name_mentions_for_review` in `formal_verification.json`.

## 6. After Downloading: Verify Locally and Hand Off

```powershell
python -m pip install "transformers>=4.45,<5" "safetensors>=0.4,<1"

python -m scripts.data.verify_stage2_histories `
  --cases PATH/formal_cases.jsonl `
  --metadata PATH/formal_metadata.jsonl `
  --base-cases data/stage2/test_no_history_cases.jsonl `
  --gold data/stage2/test_gold.jsonl `
  --expected-tasks 60 `
  --report PATH/local_verification.json
```

This downloads only the pinned tokenizer, not the model. When it passes, copy
the files to `data/stage2/test_cases.jsonl` and
`data/stage2/history_metadata.jsonl`, update `data/README.md` and
`PERSON_A_PROGRESS.md`, and give Person C the cases file. The metadata file
stays with Person A.
