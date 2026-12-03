# How Conversation Histories Are Generated (v3)

This document explains, step by step, how Person A builds the fixed
conversation histories used in the main experiment. It also separates what the
proposal requires from the choices Person A made to implement it.

- Active configuration: `data/config/history_generation_v1.json`
  (`config_id: history-generation-v3.3`; the filename is kept for compatibility)
- Code: `scripts/data/generate_histories.py`, `scripts/data/history_quality.py`,
  `scripts/data/create_fact_cards.py`
- Prompts: `prompts/history/v3/turn.md` and `prompts/history/v3/skeleton.json`
- Why v3 exists: `docs/reviews/v2_pilot_2026-11-14.md` (the v2 pilot failed review)

## 1. What the Proposal Requires

| Proposal requirement (section 3.1) | How v3 meets it |
|---|---|
| Histories at about 500, 2,000, and 4,000 tokens, plus No History | Turns are added until the total is within ±5% of the target |
| Related = discussion about the same task | Built only from the target task's own fact card |
| Unrelated = discussion about earlier, different tasks | Built only from a fixed donor task's fact card |
| 60 held-out tasks × 7 conditions = 420 cases | Unchanged: 60 × (No History + 2 types × 3 lengths) |
| "We will use templates to create histories" | A fixed conversation skeleton (template) decides what every turn does |
| Intended goal and gold labels stay unchanged | `current_request` is copied unchanged; the generator never sees labels or skill text |
| Histories that change or obscure the task are revised or excluded | Automatic per-turn quality checks plus manual review |
| Settings chosen on dev tasks, frozen before test | Tuned on the 15 dev tasks only; the config is frozen before the test run |

## 2. The Idea in One Paragraph

A history is a chat between a user and an assistant that happens *before* the
benchmark's final request. In v3 the model never writes a whole history at
once. Instead, a fixed **skeleton** says what each turn should do ("introduce
the project", "ask about an edge case", ...). A **fact card** supplies the
content: short fragments copied from a request. Qwen writes **one short turn
at a time** (about 90 tokens for the user, 170 for the assistant) and is
allowed to stop naturally. Every turn is **checked** and rewritten if it fails.
Turns are **added until the total length** falls inside the accepted range.

## 3. Step by Step

### Step 1 — Fact cards (no GPU, tracked in Git)

`python -m scripts.data.create_fact_cards` writes
`data/stage2/dev_fact_cards.jsonl` (15 tasks) and
`data/stage2/test_fact_cards.jsonl` (60 tasks).

A fact card contains up to 12 short fragments of one task's `current_request`,
in their original order. For example, for `3d-scan-calc`:

```text
- You need to calculate the mass of a 3D printed part.
- Parse the binary STL and identify the largest connected component by filtering out any scanning debris.
- Extract the Material ID and reference it with /root/material_density_table.md to find the corresponding density.
- ...
```

Rules:

- Facts come **only from the request text**. Code blocks, data rows, and
  schema lines are skipped.
- Identifiers keep their underscores (`__init__`). A line under a file-name
  heading keeps that file as context, for example
  `acc_system.py: Constructor: __init__(self, config) ...`. Without it, the
  model could not tell which file or class a line is about.
- Every fact must appear word-for-word in its request. A fact with a file
  prefix counts if the prefix and the rest each appear in the request. Both
  `create_fact_cards` and `verify_stage2_base` check this automatically, so a
  history cannot add information the request does not contain.
- Facts never come from skill names, skill descriptions, or gold labels. If a
  history contained a gold skill's description, Fixed Window and Query
  Rewriting would receive the answer, and the experiment would be invalid.

The cards are small text files. Read them once before the formal run.

### Step 2 — Choose the fact source

| History type | Fact card shown to the model | Target request shown to the model? |
|---|---|---|
| Related | the target task's own card | No (only its facts) |
| Unrelated | the donor task's card (`unrelated_donors.json`) | **Never** |

In the v2 pilot, the Unrelated prompt contained the target request "so the
model would avoid it". The model discussed the target instead. In v3 the
target request is used only by the *checker*, to detect drift.

### Step 3 — The skeleton (template)

`prompts/history/v3/skeleton.json` holds:

- `user_goals` (12). **Every user goal is a question.** The user asks and does
  not propose solutions. The first user turn introduces the project and asks
  for help with the first fact. The other 11 goals: how would you approach…,
  what does this detail mean…, what is this concept…, what could go wrong…,
  how can I check…, what should the result look like…, what to prioritize…,
  explain more simply…, common mistakes…, how does this connect…, and what to
  double-check first…
- **Goal × fact schedule**: every (goal, fact) pair is listed and shuffled
  once per fact-source task with a fixed seed. Pairs are used in that order,
  and none repeats before all have been used (11 goals × up to 12 facts = up
  to 132 pairs; a 4,000-token history needs about 40). In v3.1, goals and
  facts rotated in lockstep, so the same question came back every ~6 user
  turns. Seeding by the fact source keeps Unrelated(A) identical to
  Related(donor of A) (see Section 9).
- `assistant_goals`: answer directly with reasoning, answer with a
  step-by-step plan in prose, answer and note one trade-off or risk, or
  answer and explain a concept. Each assistant turn responds to the previous
  user turn. `assistant_summary_goal` ("…then briefly summarize what has
  been agreed") is used only every `summary_every` = 8th assistant turn. It
  was every 4th in v3.1, which read as formulaic.
- `extension_goal`: used only to add one or two sentences at the very end
  when the history is a few tokens short.

### Step 4 — Write one turn

The prompt `prompts/history/v3/turn.md` gives Qwen:

1. the fact card as background notes ("put them in your own words"),
2. the last 4 messages of the chat, so turns stay coherent,
3. the speaker, the turn goal, and a word budget,
4. rules: English prose only; no code, headings, emoji, or speaker labels; no
   new requirements, files, numbers, or claimed results; no mention of notes,
   benchmarks, retrieval, labels, or skills;
5. role rules (added in v3.2): the **user** asks a question ending in "?",
   may add one sentence of background, and does not propose technical
   methods. The **assistant** answers. If the user's idea conflicts with the
   notes, the assistant politely corrects it, and it never suggests skipping,
   changing, or ignoring anything in the notes. In v3.1, users proposed wrong
   methods (for example, "skip the attribute bytes" or "convert to ASCII STL")
   and the assistant agreed, which contradicted the task.

The first draft of every turn is greedy (`do_sample=false`) with
`repetition_penalty=1.1`. Rewrites of a rejected turn use seeded sampling
(see Step 5). There
is **no `min_new_tokens`**. In v2, forcing a minimum length stopped the model
from ending its turn, and it produced junk such as `返回搜狐imentos` and
invented extra turns. `max_new_tokens` is the turn's cap plus 40 tokens, so the
model can finish its sentence before the text is trimmed back.

### Step 5 — Clean and check the turn

`scripts/data/history_quality.py`:

1. **Clean**: drop everything from the first special-token remnant
   (`<|im_end|>`, `<tool_call>`), the first bare speaker line (`user`,
   `Assistant:`, `xcai`), or the first line in a non-Latin script. Then trim
   back to the last complete sentence.
2. **Check**. The turn is rejected if it:
   - is empty, or is shorter than both its floor (15 user / 40 assistant tokens)
     and half of its target. A mildly short turn is accepted, because the next
     turn or the final extension makes up the length;
   - contains non-English letters, emoji, a code block, or a Markdown heading;
   - contains a speaker-label line;
   - uses meta words such as *donor*, *target request*, *current request*,
     *conversation flow*, *benchmark*, *retrieval*, *routing*, *the notes*, or
     *Here's the message*;
   - contains answer-management terms (`skill ID`, `ground truth`, `gt/...`);
   - copies any 10 consecutive words from its source request. This forces
     paraphrase of whole sentences but allows technical phrases. At 8 words in
     v3.2, the phrase "identify the largest connected component by filtering
     out" made a whole history fail;
   - repeats any 8-word phrase 3 or more times, or reuses more than 20% of its
     8-word phrases from earlier turns;
   - (Unrelated only) uses 4 or more topic words that occur in the target
     request but not in the donor request (drift toward the target);
   - (user turns) neither asks a question ("?") nor makes a polite request
     ("could you…", "please…", "explain…", "walk me through…", "I'm not
     sure…"). Requests were accepted from v3.3 on, after the model's
     "Could you explain …." turns were rejected for ending with a period;
   - (user turns) shares more than 50% of its content words with an earlier
     user turn. This is only a near-duplicate backstop. Paraphrased repeats in
     the v3.1 review scored 0.20–0.36, which is also normal for different
     questions about the same fact, so the goal × fact schedule is what
     actually prevents repetition.
3. **Rewrite**: a rejected turn is regenerated with the reasons appended to
   the prompt ("Your previous draft was rejected because…"). Each turn gets
   up to 4 attempts. Attempt 1 is greedy. Attempts 2–4 use **seeded sampling**
   (`temperature 0.7`, `top_p 0.9`, from `retry_sampling` in the config). In
   the v3.2 run, greedy rewrites often reproduced nearly the same rejected
   text three times. The seed is derived from the case ID, the turn position,
   and the attempt number (`stable_seed`), so a rerun with the same software
   and hardware gives the same text. GPU kernels are not bit-identical across
   devices, which is acceptable because the histories are generated once and
   then frozen as files.

### Step 6 — Assemble to the target length

The accepted ranges are 475–525, 1,900–2,100, and 3,800–4,200 tokens.
Length is the sum of `len(tokenizer.encode(content, add_special_tokens=False))`
over all messages, using the pinned Qwen2.5-3B-Instruct tokenizer. Roles and
`current_request` are not counted.

Assembly loop:

1. Add a user turn (target 90 tokens, at most 160).
2. Add an assistant turn (target 170, at most 260). When the history is close
   to the lower bound, this turn is aimed at the middle of the remaining window.
3. A turn that would exceed the upper bound is trimmed at a **sentence
   boundary**, never mid-sentence.
4. If the total is slightly below the lower bound but there is no room for
   another user/assistant pair, the last assistant turn is **extended** by one
   or two sentences (up to 3 tries).
5. Stop when the total is inside the range. The history always starts with
   the user and ends with the assistant.

Message count depends on how long Qwen actually writes. Qwen tends to write
short user questions, so expect roughly 6–12 messages for 500 tokens, about 30
for 2,000, and about 60 for 4,000. The first v3 run produced 30 messages for a
2,000-token history. In v2 there were always 4 messages, which forced 1,000+-token
single messages and heavy repetition.

If a turn still fails after 3 attempts, the whole history is retried once with
the goal and fact rotation shifted by one (`max_history_attempts = 2`). If that
also fails, the checkpoint records `status: error`, and the case is retried
later with `--retry-errors`.

### Step 7 — Checkpoint, materialize, verify

- Every finished history is appended to a checkpoint file immediately, so a
  Kaggle session can stop at any time and resume later.
- A saved success is reused only if it has the **same `config_id`** and still
  passes every check. Old v2 records are therefore never reused.
- `--materialize-only` combines the checkpoint into:
  - `*_cases.jsonl`: the model-safe cases given to Person C
    (`case_id, task_id, split, condition_id, current_request, history`), and
  - `*_metadata.jsonl`: token counts, message count, rejected drafts, donor,
    model, prompt version, time, and GPU memory. These are kept separate from
    model inputs.
- `scripts/data/verify_stage2_histories.py` checks completeness (7 conditions
  per task), unchanged requests, lengths (with a tokenizer recount), the
  config version, leakage, and **every quality rule above**. With `--gold` it
  also lists any gold skill name that appears in a history. This list is for
  manual review only: a Related history may legitimately use a domain word
  that is also part of a skill name.

## 4. Settings Reference

All values are in `data/config/history_generation_v1.json` → `generation`.

| Setting | Value | Meaning |
|---|---|---|
| `do_sample` | false | First draft of every turn is greedy and deterministic |
| `retry_sampling` | temperature 0.7, top_p 0.9 | Seeded sampling for rewrite attempts only |
| `repetition_penalty` | 1.1 | Mild penalty against copying and looping |
| `turn_tokens.user` | min 15 / target 90 / max 160 | User turn size |
| `turn_tokens.assistant` | min 40 / target 170 / max 260 | Assistant turn size |
| `extra_new_tokens` | 40 | Room to finish a sentence before trimming |
| `recent_messages` | 4 | Chat context shown to the model |
| `max_turn_attempts` | 4 | Drafts per turn (1 greedy + up to 3 sampled rewrites) |
| `max_extension_attempts` | 3 | Tries to close a small final gap |
| `max_history_attempts` | 2 | Whole-history retries with shifted rotation |
| `max_turns` | 120 | Safety stop (4,000-token histories need about 60 messages) |
| `length_tolerance_fraction` | 0.05 | ±5% around each target |
| `seed` | 282 | Recorded for completeness; greedy decoding does not sample |

Change these only on dev tasks. After the dev-task histories pass manual review, freeze
the config. Any later change requires a new `config_id` and a full regeneration.

## 5. Why Qwen2.5-3B and Its Tokenizer

- The proposal names no model for writing histories. Qwen2.5-3B-Instruct is
  already the project's rewriter, and short, guided turns are within its
  ability. In the v2 pilot, the two short-message histories (500 tokens) were
  the only acceptable ones.
- The tokenizer only *measures* length. It did not cause the v2 failures.
  The proposal's separate 256-token limit for retrieval input uses the E5
  tokenizer and is handled by Persons B and C.
- Limitation to state in the report: the same model writes the histories and
  later rewrites queries. If the dev pilot still fails, a fallback is to fill
  the skeleton with fixed sentence templates and no model at all.

## 6. Commands

```powershell
# One-time / after a base-artifact change (no GPU)
python -m scripts.data.create_fact_cards
python -m scripts.data.verify_stage2_base
python -m scripts.data.verify_history_generation_config

# Plan only (no model)
python -m scripts.data.generate_histories `
  --base-cases data/stage2/dev_no_history_cases.jsonl `
  --donors data/stage2/dev_unrelated_donors.json `
  --fact-cards data/stage2/dev_fact_cards.jsonl `
  --task-limit 2 --dry-run

# Package everything Kaggle needs
python -m scripts.data.build_kaggle_bundle
```

GPU generation itself runs on Kaggle; see `docs/kaggle_history_runbook.md`.

## 7. Version History

| config_id | Date | Change | Why |
|---|---|---|---|
| history-generation-v3 | 2026-11-14 | First v3 design | Replaced v2 after its pilot failed review |
| history-generation-v3.1 | 2026-11-14 | User/assistant floors 40/60 → 15/40 tokens; "too short" only below half the target; `max_turns` 60 → 120; rejection reasons recorded in metadata and the log | First Kaggle run: Qwen writes ~20–35-token user questions, so every 500-token history failed with "too short" and the 2,000-token history needed 15 rewrites; 4,000-token histories would have hit the 60-message limit |
| history-generation-v3.2 | 2026-11-14 | User turns must be questions (checked); assistant must correct conflicts with the notes; 12 question-form user goals; shuffled goal × fact schedule; summaries every 8th assistant turn; near-duplicate user-question check; fact cards keep `__init__` and file-name context | v3.1 smoke test passed the automated checks but failed manual review: user-proposed methods contradicted the task and the assistant agreed, the same questions recurred every ~6 turns, and a fact-card bug produced `init` (see `docs/reviews/v3_smoke_tests_2026-11-14.md`) |
| history-generation-v3.3 | 2026-11-14 | Copy check 8 → 10 consecutive words; user turns may be polite requests as well as questions; rewrites use seeded sampling (temperature 0.7, top_p 0.9); 4 drafts per turn | v3.2 Kaggle run, stopped after 2 of 12 histories: `related-2000` failed because one assistant turn was rejected 3 times for the 8-word technical phrase "identify the largest connected component by filtering out"; 8 "must ask a question" rejections for "Could you explain …." turns; greedy rewrites repeated the rejected draft |
| history-generation-v3.4 | 2026-11-20 | Turn prompt rewritten (user owns the project, notes are fixed facts, no lists/bold, no drafts or versions); first goal in the first person; goals 4 and 9 ask about implementation mistakes instead of whether a fact is right; new checks reject meta-talk ("revised draft"), prompt echo ("What this message should do:"), lists and bold, user turns that open with Sure/Certainly or sound like the assistant, and user turns that question a task fact not in the request; leading "Sure," and meta preambles are stripped before checking; rewrite feedback no longer says "draft"; required-facts support for history-dependent requests (`--dependent-requests`) | v3.3 15-dev-task run review: meta-talk in 10/90 histories, prompt echo 1, lists 6, user turns opening with an acknowledgement 264/2,050, assistant-like user turns 19, bad first user turn in 58/90 (baseline in `data/stage2/provisional/dev15_v3.3_style_report.json`) |
| history-generation-v3.5 | 2026-11-20 | Removed the user rule that limited questions to "how to carry out, check, or avoid mistakes" (replaced by "ask something new that earlier messages have not asked"); rewrite feedback again asks for "a new message that fixes this"; every rejected draft is saved with its reasons to `--rejected-drafts` (Person A only); the smoke cell reports failures instead of stopping the notebook | v3.4 two-task smoke run: 4 of 12 histories failed after a user turn was rejected 4 times in a row (repeated earlier question, 10 words copied from the task, too short), against 12/12 for v3.3 on the same tasks. The narrow question rule and the weaker feedback are the likely causes; the rejected text was not saved, so the cause could not be confirmed |

**Retry fix (2026-11-16, same `config_id`).** In the 15-dev-task run, 88 of
90 histories succeeded. The other two (`exoplanet-detection-period__unrelated-4000`,
`spring-boot-jakarta-migration__related-4000`) failed again with the identical
error in every `--retry-errors` round, because a retry reused attempt numbers
1–2 and therefore the same goal rotations and sampling seeds. A retry now
continues after the attempts recorded in the checkpoint (attempts 3–4, then
5–6, …), which gives new rotations. Histories that succeed on their first run
are generated exactly as before, so the `config_id` is unchanged.
`attempt_count` in the metadata can therefore exceed `max_history_attempts`.

Each `config_id` change invalidates checkpoints from older versions. They are
regenerated automatically and never mixed with new ones.

## 8. Current Status (2026-11-18)

- Done (local, no GPU): fact cards for all 75 tasks, the v3.3 generator,
  quality checks, verifier, config verifier, two Kaggle notebooks, and the
  bundle builder. All 59 unit tests pass, including regression tests for every
  problem found so far.
- v3.1 and v3.3 two-task smoke tests passed the automated checks but failed
  manual review (`docs/reviews/v3_smoke_tests_2026-11-14.md`).
- **15-dev-task run (2026-11-18, two T4s):** 90/90 histories, every automated
  check passes, 3.55 GPU hours. This replaces the planned five-task pilot and
  gives the runtime estimate for the test run (about 14 GPU hours, about
  7 hours on two T4s). The output is kept as **provisional** development data
  in `data/stage2/provisional/` with a list of known problems: rewrite
  meta-talk in 13/90 histories, user turns opening with "Sure," (13%), user
  turns speaking like the assistant, and occasional contradictions.
- **v3.4 (2026-11-20):** the two-task smoke run failed 4 of 12 histories;
  v3.5 fixes the likely causes and logs rejected drafts (see the table).
- **v3.4/v3.5 (2026-11-20, local only):** fixes for the problems above, with
  regression tests copied from the v3.3 output, and generator support for
  history-dependent requests. Not yet run on Kaggle. To judge it, rebuild the
  bundle and run `notebooks/stage2_dev15_two_gpu_kaggle.ipynb`
  (`PREFIX='dev15_v35'`); section 5 prints the style report next to the v3.3
  numbers.
- Next: an API model backend, a model
  comparison on the dev tasks with blind review, a frozen configuration, and
  then the 420 test cases.

## 9. Design Properties to Report

- **Shared texts across conditions (holds only partly in v3.3).** Unrelated
  histories are written from the donor's facts with the donor as seed, so
  `X__unrelated-N` matches `donor(X)__related-N` **until the first rewritten
  turn**. v3.3 seeds rewrite sampling by case ID, so the two texts then
  diverge. To report this property, seed rewrites by fact source and length
  instead (planned for v3.4). When it holds, Related and Unrelated draw on the
  same pool of history texts and differ only in their relevance to the final
  request.
- **Approximate nesting across lengths.** With greedy decoding, the
  2,000-token history usually begins with the same turns as the 500-token one,
  and the 4,000-token history with the 2,000-token one. Length then mostly
  means "more of the same conversation". This is not guaranteed: a
  whole-history retry uses a different schedule.
