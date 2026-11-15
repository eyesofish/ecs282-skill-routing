# Kaggle Runbook for Stage 2 Histories

This runbook is for Person A. It generates fixed histories; it does not train or
fine-tune a model.

## Before Starting

1. Push branch `sijia/dataset` so Kaggle can clone the current code.
2. Create a Kaggle Notebook and enable Internet.
3. Select `Settings -> Accelerator -> GPU`.
4. Import `notebooks/stage2_history_generation_kaggle.ipynb`.

Do not select TPU. The project uses the standard Transformers/PyTorch GPU path.
Kaggle already provides CUDA-compatible PyTorch, so the notebook installs
`requirements-kaggle.txt` and deliberately does not replace `torch`.

## Phase 1: Dev Pilot

Run notebook cells through the pilot verifier. The pilot uses two development
tasks, not test tasks. It should produce:

```text
pilot_checkpoint.jsonl   12 latest-or-earlier generation attempts
pilot_cases.jsonl        14 cases: 2 No History + 12 generated
pilot_metadata.jsonl     12 generation metadata records
pilot_verification.json  automated validation summary
```

The verifier must exit successfully and report:

```text
tasks: 2
cases: 14
generated_histories: 12
tokenizer_recounted: true
leakage_flags: 0
```

The generator applies the same leakage rules before accepting a checkpoint
record. If a model response mentions answer-management terms such as `skill ID`
or `ground truth`, that whole history is rejected and retried automatically.
Because generation is deterministic, every retry adds a numbered revision
instruction so it does not reproduce the rejected draft verbatim. The final
verifier repeats the leakage check independently.

Then manually inspect at least one Related and one Unrelated history at every
length. Check that Related stays in the target domain, Unrelated stays on the
donor topic, neither repeats the current request, and the conversation sounds
coherent.

If the prompt needs revision, revise and re-run only on dev. Do not tune the
prompt after viewing test histories.

After the two-task functional smoke test passes, expand the same dev pilot to
five tasks (`--task-limit 5`). This produces the proposal's 30 generated-history
requests (plus five No History controls). The checkpoint metadata records
per-history generation seconds and peak allocated GPU bytes; summarize these
before starting held-out test generation.

## Phase 2: Formal Test Generation

Only after the pilot is accepted, run three formal batches. Set:

```python
RUN_FORMAL_BATCH = True
FORMAL_TASK_LIMIT = 20
FORMAL_TASK_OFFSET = 0  # then 20, then 40
```

Preserve the same `formal_checkpoint.jsonl` between sessions. After all three
batches succeed, set `FINALIZE_FORMAL = True`. Finalization does not load Qwen;
it combines the checkpoint into the complete artifacts and runs strict
verification.

Each 20-task batch is also verified immediately and must report 20 tasks, 140
cases, 120 generated histories, tokenizer recount enabled, and zero leakage
flags before its checkpoint is carried into the next session.

The formal run uses all 60 test tasks and produces:

```text
formal_checkpoint.jsonl  append-only recovery data
test_cases.jsonl         420 complete answer-free cases
history_metadata.jsonl   360 generation metadata records
formal_verification.json strict verification summary
```

The final verifier must report exactly 60 tasks, 420 cases, 360 generated
histories, 60 cases in each of the seven conditions, tokenizer recount enabled,
and zero leakage flags.

## Checkpoint and Session Recovery

The generator flushes and synchronizes every completed record before moving to
the next job. Re-running with the same checkpoint skips successful cases and
`--retry-errors` retries failed cases.

Kaggle working storage is session-scoped unless saved as a Notebook output.
Before a session ends:

1. Run the ZIP cell.
2. Download `person-a-stage2-output.zip`, or save a Notebook version whose
   output contains the checkpoint.
3. In a new session, upload/attach the previous checkpoint.
4. Copy it back to the checkpoint path before rerunning the generator.

Never start a later session with an empty checkpoint unless intentionally
restarting the entire run.

## Local Verification After Download

Extract the ZIP and run the strict verifier locally after installing only the
tokenizer dependencies:

```powershell
python -m pip install "transformers>=4.45,<5" "safetensors>=0.4,<1"

python -m scripts.data.verify_stage2_histories `
  --cases PATH_TO/test_cases.jsonl `
  --metadata PATH_TO/history_metadata.jsonl `
  --base-cases data/stage2/test_no_history_cases.jsonl `
  --expected-tasks 60 `
  --report PATH_TO/local_verification.json
```

The local command downloads only the pinned tokenizer, not the full language
model. After it passes, copy the formal case and metadata artifacts into the
repository paths documented in `data/README.md` and run the complete Person A
handoff checker.

## Manual Quality Review

Automated checks cannot prove semantic Related/Unrelated quality. Review at
least 18 histories: one sample for every combination of history type and length
from three different tasks. Record reviewer, case IDs, pass/fail, and notes.
Every automatically flagged or failed generation must also be reviewed.
