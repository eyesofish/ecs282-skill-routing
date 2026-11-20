# Stage 2 Kaggle Pilot Record — 2026-11-14

## Purpose and Status

This record documents Person A's first GPU history-generation pilot. The run
was a two-task functional smoke test, not the proposal's five-task resource
pilot and not a formal test run.

**Final decision:** the pipeline passed automated structural validation, but
the generated text failed manual quality review. Preserve the outputs as
diagnostic evidence only. Do not hand them to Persons B/C and do not use them
for reported experiments.

## Environment

- Platform: Kaggle Notebook
- GPU observed by PyTorch: Tesla T4 (two T4 devices were listed by
  `nvidia-smi`)
- Generator: pinned Qwen2.5-3B-Instruct configuration in
  `data/config/history_generation_v1.json`
- Active generation configuration: `history-generation-v2`
- Prompts at setup time: `prompts/history/v2/related.md` and
  `prompts/history/v2/unrelated.md`
- Input bundle: private Kaggle dataset `ecs282-stage2-bundle`
- Kaggle repository copy: `/kaggle/working/ecs282-stage2`
- Kaggle output directory: `/kaggle/working/person-a-stage2`

The CUDA stub warning emitted by another imported library did not prevent the
PyTorch model from loading and completing generation.

## Planned and Generated Matrix

The dry run reported:

```text
planned tasks: 2
planned generated histories: 12
planned total cases including No History: 14
```

Tasks used:

- `3d-scan-calc`
- `adaptive-cruise-control`

For each task, the pilot generated Related and Unrelated histories at 500,
2,000, and 4,000 target tokens, plus the existing No History control.

## Generation and Leakage Retry

All 12 histories initially completed with `status=success`. The strict
verifier then found the forbidden phrase `skill ID` in:

```text
3d-scan-calc__related-2000__v1
```

The first retry reproduced the same phrase because generation was greedy and
deterministic and the prompt had not changed. The dev prompt was revised in the
Kaggle session, the affected checkpoint record was marked for retry, and only
that one history was regenerated. The other 11 records were resumed from the
checkpoint.

This exposed two implementation requirements now recorded in the repository:

1. Apply leakage checks before accepting a generated checkpoint record.
2. Change the retry prompt for deterministic generation so a rejected draft is
   not reproduced verbatim.

Relevant commits:

- `5b34e50 fix: retry leaked histories`
- `d4f8ed1 fix: vary deterministic retries`

## Automated Verification Result

After regenerating the flagged history, the verifier passed:

```json
{
  "tasks": 2,
  "cases": 14,
  "generated_histories": 12,
  "condition_counts": {
    "no-history": 2,
    "related-500": 2,
    "related-2000": 2,
    "related-4000": 2,
    "unrelated-500": 2,
    "unrelated-2000": 2,
    "unrelated-4000": 2
  },
  "tokenizer_recounted": true,
  "leakage_flags": 0
}
```

The command returned exit status 0 and wrote
`pilot_v2_verification.json`.

Automated success means that case counts, top-level message structure, token
counts, metadata correspondence, current-request fidelity, and the implemented
leakage patterns passed. It does not establish semantic or conversational
quality.

## Manual Review Findings

The following `3d-scan-calc` conditions were inspected:

| Condition | Actual tokens | Length result | Manual result |
|---|---:|---|---|
| Related 500 | 489 | Pass (475–525) | Needs revision |
| Related 2,000 | 2,087 | Pass (1,900–2,100) | Fail |
| Related 4,000 | 4,070 | Pass (3,800–4,200) | Fail |
| Unrelated 500 | 522 | Pass (475–525) | Fail |
| Unrelated 2,000 | 2,054 | Pass (1,900–2,100) | Fail |
| Unrelated 4,000 | 4,192 | Pass (3,800–4,200) | Fail |

Observed problems:

- Related histories repeated or closely paraphrased too much of the current
  request.
- Long messages repeated code, questions, paragraphs, and emoji to satisfy the
  minimum token length.
- Outputs contained corrupt or irrelevant fragments such as `返回搜狐imentos`,
  `xcai`, and `ecure`.
- Some message bodies embedded extra `user`/`assistant` turns instead of
  remaining one clean message.
- Some code blocks were duplicated or truncated in the middle.
- Several technical claims and code examples were incorrect, including invalid
  connected-component and volume calculations.
- Unrelated histories explicitly discussed the donor/target distinction and
  then switched from Adaptive Cruise Control to the target STL task. This is a
  direct failure of the Unrelated condition.
- The model exposed prompt concepts such as “donor request,” “target request,”
  and “conversation flow.”

## Root Cause Assessment

The current implementation forces every history, including 2,000- and
4,000-token histories, into exactly four messages. A small instruction model
therefore has to produce extremely long individual turns and degenerates into
repetition and padding.

The Unrelated prompt also shows the target request to the generator so it can
be told what not to discuss. In practice, the model mentions and follows that
target. The target should not be placed in the Unrelated generation prompt.

## Required Redesign Before the Next GPU Run

The next implementation should:

1. Use approximately 4 messages for 500 tokens, 10 messages for 2,000 tokens,
   and 20 messages for 4,000 tokens.
2. Keep individual messages near 125–250 tokens and alternate user/assistant.
3. Generate Unrelated history from the donor topic only; do not expose the
   target request to the model.
4. Reject embedded role labels, prompt-meta language, CJK contamination in
   English benchmark histories, excessive emoji, repeated long spans, repeated
   code blocks, and unfinished fences.
5. Add an Unrelated target-overlap safeguard in addition to manual review.
6. Prefer discussion and planning over executable code blocks in synthetic
   histories.
7. Re-run the two-task smoke test with a new checkpoint and output filenames.
8. Only after automated and manual review pass, run the proposal's five-task / 
   30-history resource pilot.
9. Freeze the accepted model, prompt, and validation configuration before any
   formal test generation.

The proposal fixes total history lengths and Related/Unrelated conditions, but
does not require exactly four messages, so changing the message counts remains
within the approved project design.

## Second-Pass Diagnosis of All 12 Histories (2026-11-14)

The first manual review covered only `3d-scan-calc`. A second pass read the
Kaggle notebook source (`282-v1.ipynb`) and measured all 12 histories in the
diagnostic ZIP. It found causes beyond the four-message design.

### Measurements

| Case | Repeated 8-gram share | Emoji | Unbalanced ``` | Embedded role lines | Junk/CJK | Prompt-meta words |
|---|---:|---:|---|---:|---|---:|
| 3d related-500 | 0% | 0 | no | 0 | no | 0 |
| 3d related-2000 | 2% | 282 | no | 2 | yes | 0 |
| 3d related-4000 | **52%** | 0 | no | 1 | yes | 0 |
| 3d unrelated-500 | 1% | 5 | no | 0 | yes | 2 |
| 3d unrelated-2000 | 9% | 47 | yes | 1 | yes | 7 |
| 3d unrelated-4000 | **39%** | 41 | yes | 6 | yes | 5 |
| acc related-500 | 3% | 0 | yes | 0 | no | 0 |
| acc related-2000 | 10% | 2 | yes | 0 | yes | 0 |
| acc related-4000 | 9% | 0 | yes | 0 | yes | 1 |
| acc unrelated-500 | 1% | 3 | no | 1 | yes | 0 |
| acc unrelated-2000 | 5% | 0 | yes | 1 | yes | 0 |
| acc unrelated-4000 | 22% | 154 | no | 3 | no | 2 |

Only the two Related 500 histories are close to usable. Every checkpoint record
succeeded on attempt 1, so the quality problems never triggered a retry.

### Root causes

1. **`min_new_tokens` forbids the end-of-turn token (primary cause of corruption).**
   `QwenGenerator.generate` passes `min_new_tokens` equal to the per-message
   minimum. Hugging Face suppresses the EOS/`<|im_end|>` token until that minimum
   is reached. When Qwen finishes a natural message early, it cannot stop and
   emits filler: `返回搜狐imentos`, `<tool_call>`, `xcai`, `ecure`, followed by an
   invented `user`/`assistant` turn. That explains the junk, the embedded role
   labels, and the restarted conversations inside one message. The same junk
   string appears in 10 of 12 histories at exactly these boundaries.
2. **`max_new_tokens` truncates mid-sentence and mid-code.** Each message is cut
   at a hard upper bound rather than ending naturally, so code fences stay open
   (7 of 12 histories) and sentences stop halfway.
3. **Per-message budgets far exceed what a 3B model sustains.** With four
   messages, 4,000-token histories need 1,140–1,260 tokens per message. Qwen pads
   by repeating code, questions, and emoji (52% repeated 8-grams in
   `3d related-4000`).
4. **The Unrelated prompt shows the target request.** The `3d-scan-calc` Unrelated
   500 history is about STL parsing from its *first* message, before any junk
   appeared. The model treated `<target_request>` as the topic and later wrote
   “The donor request was about … the target request was about …”.
5. **Corruption propagates.** `conversation_so_far` is fed back verbatim, so junk
   and fake turns in message *n* are copied into later messages.
6. **The verifier does not check quality.** `LEAKAGE_PATTERNS` checks only
   `ground truth`, `skill ID`, and `gt/…`. Length, structure, and that leakage
   check passed, so the run reported success.
7. **Process/provenance gap.** Notebook cell 9 appended a rule to
   `prompts/history/v2/related.md` inside the Kaggle session. The regenerated
   `3d related-2000` therefore used a prompt that does not exist in Git, while
   its metadata still says `history-v2`. Notebook cells were also run out of order
   (cells 8–9 after cell 7, then cell 7 rerun).
8. **The v1 failure motivated the bad fix.** The v1 checkpoint shows outputs that
   were too short (123 tokens for a 500 target) and invalid JSON. Forcing length
   with `min_new_tokens` fixed the counts but caused causes 1–3.

### Additional observations

- `device_map="auto"` split the 3B fp16 model across both T4s (~3.26 GB each).
  One T4 is enough, and a single device avoids cross-GPU overhead.
- Generation time per task was about 884 s (≈30 s / 128 s / 280 s for
  500 / 2,000 / 4,000). At that rate, 60 test tasks need ≈14.7 GPU-hours before
  retries, which exceeds one 12-hour Kaggle session and much of the weekly quota.
- The “Could not find cuda drivers” line comes from TensorFlow's stub; PyTorch
  used the GPU normally.

### Fix direction (no code changed yet)

- Stop forcing length per message. Generate natural, short turns
  (~120–250 tokens), with EOS allowed, and **assemble** histories by adding
  turns until the total enters the ±5% window. Trim only at a turn boundary,
  or with one final short closing turn.
- Strip anything after the first `<|im_end|>`/role-like line. Reject the turn if
  it contains junk tokens, non-English script, fake role lines, unbalanced
  fences, or more than a few emoji.
- Unrelated: give the model only the donor request. Add an automatic
  target-overlap check (keywords/8-gram overlap with the target request) and a
  prompt-meta blacklist (`donor`, `target request`, `current request`,
  `conversation flow`, `### Target`).
- Prefer prose and planning over code. Disallow code blocks or cap them per turn.
- Make quality checks part of acceptance (retry/reject), not only of the final
  verifier.
- Never edit prompts inside Kaggle. Change them in Git, bump the version, and
  rebuild the bundle.
- Consider the proposal's “templates to create histories” wording. A
  template-plus-short-LLM-turn design is more controllable and faster than
  free-form generation.

### Resolution: history-generation v3 (implemented locally 2026-11-14)

| v2 root cause | v3 change | Where |
|---|---|---|
| 1. `min_new_tokens` blocked end-of-turn → junk and fake turns | Removed. Each turn may stop naturally; the config verifier rejects `min_new_tokens` | `QwenBackend.generate`, `verify_history_generation_config.py` |
| 2. Hard `max_new_tokens` cut → open fences, half sentences | Cap + 40 tokens of slack, then trim at a sentence boundary; reject a turn that has no complete sentence | `fit_to_cap`, `clean_turn` |
| 3. Four huge messages → repetition | Short turns (~90 user / ~170 assistant tokens) added until the total length is reached: about 4, 18, and 35 messages | `assemble_history` |
| 4. Target request shown in the Unrelated prompt | The prompt has no request placeholder at all; Unrelated sees only donor facts; the target is used only for a drift check | `turn.md`, `plan_jobs`, `target_only_terms` |
| 5. Junk fed back into later prompts | Turns are cleaned and checked before they enter the chat context | `TurnWriter.write` |
| 6. Verifier checked no quality | The same per-turn rules run inside generation (reject and rewrite) and in the final verifier (fail) | `history_quality.py`, `verify_stage2_histories.py` |
| 7. Prompt edited in Kaggle | Prompts are versioned in Git; the notebook asserts the config version; reused checkpoints must match `config_id` | notebook, `checkpoint_success_is_safe` |
| 8. Free-form generation in general | Template skeleton + request-only fact cards, as written in the proposal | `skeleton.json`, `create_fact_cards.py` |

Regression check: the v3 quality rules reject all 12 v2 pilot histories, and
`clean_turn` recovers the clean first message from the junk-contaminated
`3d-scan-calc` Unrelated 500 sample. Representative strings are kept in
`tests/test_history_quality.py`.

No v3 history has been generated on a GPU yet. The next step is the Phase A
smoke test in `docs/kaggle_history_runbook.md`.

## Saved Diagnostic Artifacts

Kaggle created:

```text
/kaggle/working/person-a-stage2-output.zip
```

Contents reported by the notebook:

```text
pilot_checkpoint.jsonl
pilot_v2_cases.jsonl
pilot_v2_checkpoint.jsonl
pilot_v2_metadata.jsonl
pilot_v2_verification.json
```

`pilot_checkpoint.jsonl` is the earlier failed v1 diagnostic checkpoint.
The `pilot_v2_*` files are the successful-structure but manually rejected v2
pilot. None is a final dataset artifact.

Recommended local filename:

```text
person-a-stage2-output-2026-11-14-diagnostic.zip
```

If extracted inside this repository, place it under
`data/stage2/work/pilot_2026-11-14/`; `data/stage2/work/` is Git-ignored. Keep
large/generated diagnostics out of normal Git commits.

## Stop/Go Decision

- Two-task pipeline connectivity: **PASS**
- Automated artifact verification: **PASS**
- Manual history quality: **FAIL**
- Five-task resource pilot: **DO NOT START YET**
- Formal 60-task generation: **DO NOT START**
- Next action: redesign generation and quality validation, test locally, build
  a new Kaggle bundle, then rerun the two-task smoke test from a fresh
  checkpoint. See “Second-Pass Diagnosis” above for the specific causes the
  redesign must remove.
