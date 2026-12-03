# Frozen History Generation Configuration (2026-11-24)

Freeze record for issue #11. From this point the formal test histories are
generated with exactly this configuration. Any change to the config, prompts,
skeleton, quality rules, or fact cards needs a new `config_id` and a full
regeneration.

## What Is Frozen

| Item | Value |
|---|---|
| Config | `data/config/history_generation_v1.json`, `config_id` `history-generation-v3.5`, `freeze.status` `frozen` |
| Model and tokenizer | `Qwen/Qwen2.5-3B-Instruct` at revision `aa8e72537993ba99e69dfaafa59ed015b17504d1` |
| Prompts | `prompts/history/v3/turn.md` (`history-v3.5`), `prompts/history/v3/skeleton.json` (`history-skeleton-v3.4`) |
| Quality rules | `scripts/data/history_quality.py` (required facts match whole paths, identifiers, and numbers only; an absolute-path fact must be a complete path literal, tightened on 2026-11-25 after the PR #20 review, before any formal history was generated; this affects only the dependent histories, so main generation and `config_id` are unchanged) |
| Inputs | `data/stage2/test_no_history_cases.jsonl`, `test_fact_cards.jsonl`, `unrelated_donors.json`, `history_dependent_requests.jsonl` |
| Length | Qwen tokens of message content only, target ±5% (500 → 475–525, 2,000 → 1,900–2,100, 4,000 → 3,800–4,200) |
| Seed | 282; greedy decoding, sampled retries (temperature 0.7, top-p 0.9) |

## Decisions

- **Why v3.5.** On the 15 dev tasks, 89 of 90 histories passed all checks,
  every length was in range, and the problems found in v3.3 (meta-talk,
  prompt echo, lists, "Sure," openings, assistant-like user turns) all
  dropped to 0. Review record: `docs/reviews/dev15_v35_review_2026-11-24.md`.
- **Generator comparison: not run.** Qwen2.5-3B-Instruct is kept. v3.5 meets
  the dev quality targets, and the schedule does not allow another dev cycle.
  This is stated as a limitation in the report.
- **Dependent practice run on dev tasks: not run.** Placing and matching the
  required facts is covered by unit tests and synthetic end-to-end runs. The
  formal verifier (`--dependent-requests`) rejects every dependent history
  that misses a required fact, so a failure cannot reach the case file.
- **Known issue.** The user-doubt rule can reject a correct user turn that
  contrasts two formats ("09:00 AM instead of 9:00 AM"). One dev history
  failed this way. Such test histories are retried with `--retry-errors`. If
  one still fails, it is reported to the team; the config is not changed.

## Amendment: Quality Fallback (2026-11-25)

Formal session 1 (main test tasks 1-30) produced 153 of 180 histories; 27
failed in all three retry rounds. They affect 13 of the 30 tasks. The causes:

| Cause | Histories |
|---|---|
| A meta word that is part of the task itself ("routing" in a BGP task, "retrieve" in a search task) | 6 |
| Copying 10 words of the task text, often a long proper name (for example the donor "syzkaller syzlang support for the linux parallel port driver ppdev") | 15 |
| Repeating earlier messages | 5 |
| User-doubt rule ("rather than") | 1 |

Because Persons B and C need complete case files now, Person A decided not
to drop these cases and not to change the rules (a better generator may fix
them later). Instead:

- A history that still fails after the normal retry rounds gets one more
  round with `--quality-fallback`. A turn that fails every rewrite keeps its
  draft with the fewest problems, unless any problem is a **hard** one:
  missing required fact, answer-management words, non-English text, speaker
  label, or a cut-off sentence. Length, leakage, and required facts are still
  enforced.
- Such histories are saved with `quality_fallback: true` and their
  `quality_issues` in the metadata. The verifier accepts them only with
  `--allow-quality-fallback`, still rejects any hard problem, and lists them
  in its report. `formal_manifest.json` gives their count per set.
- Normal generation and every earlier success are unchanged (checked: all
  153 session 1 successes still pass), so `config_id` stays
  `history-generation-v3.5`. The decision is recorded in the config's
  `freeze.quality_fallback`.
- The case files given to Persons B and C do not show the flag. Person A
  gives them the list of flagged case IDs, so analyses can be run with and
  without these cases.

## Amendment: Required Facts in the Dependent Fallback (2026-11-26)

Session 2 produced all 360 main histories but only 9 of the 60
history-dependent histories. Each dependent history must contain every
removed detail word for word (a hard rule; without it the diagnostic does not
measure anything), and the 3B model rarely reproduces long details such as
"detect a potential gravitational wave signal from a binary black hole
merger" exactly. The proposal (sections 3.1, 4.2, 5.2) requires this set, so
Person A decided:

- In the quality fallback, a user draft whose **only** hard problem is a
  missing required fact gets the missing facts appended verbatim:
  "... How should I start? For reference: <fact>; <fact>." The draft is
  shortened at a sentence boundary if needed so the turn stays within its
  token cap (the longest such sentence is 70 Qwen tokens; the user cap is
  160). All 53 required-fact groups of the 20 records match after insertion.
- Drafts in the model's own words are preferred; insertion is used only when
  no draft contains the facts.
- Such histories are flagged `quality_fallback` and list the inserted facts
  per message in `inserted_required_facts` (metadata only). The 9 histories
  from session 2 are unchanged.
- This runs as formal session 3: the dependent part only, straight to the
  fallback round (session 2 already ran the normal rounds).

## Amendment: Packing Required Facts in Short Histories (2026-11-27)

Session 3 produced 59 of the 60 dependent histories (53 quality fallback, 49
with inserted facts). The one failure, `syzkaller-ppdev-syzlang` at 500
tokens, has 11 required details (124 Qwen tokens) in four groups; four full
exchanges do not fit in 475-525 tokens, so the history reached its length
before the last group (both fallback attempts). Its 2,000 and 4,000 versions
succeeded. Person A decided:

- In the quality fallback only, when the remaining budget affords fewer
  typical exchanges (user target + assistant target) than there are
  remaining fact groups, the remaining facts are repacked, in order, into as
  few user turns as fit a user message (at most user max - 2 x user min
  tokens of facts per turn).
- Also in the fallback only, an assistant turn leaves room for the fact
  groups that still need a user turn (their facts plus a minimal exchange).
- Normal rounds are unchanged, and the 59 finished histories are kept as
  they are. In a local simulation with the real Qwen tokenizer and a
  stand-in model, all 20 dependent requests at 500 tokens succeed with this
  rule and 9 of 20 without it.
- The failed history is regenerated by running formal session 3 again with
  the session 3 checkpoints.

## Deliverables

| Set | Cases | Generated histories | File (Kaggle output) | Goes to |
|---|---|---|---|---|
| Main | 420 = 60 test tasks × (No History + Related/Unrelated × 500/2,000/4,000) | 360 | `formal_main_cases.jsonl` | Persons B and C |
| History-dependent | 80 = 20 tasks × (No History + Related × 500/2,000/4,000) | 60 | `formal_dependent_cases.jsonl` | Persons B and C, separately |

Each set is delivered with this config and the SHA-256 of its case file
(`formal_manifest.json`). Metadata, checkpoints, logs, rejected drafts, and
verification reports stay with Person A. Gold files are never part of a
delivery.

## Reproduce

On your computer (every check must pass):

```powershell
python scripts/integration/check_person_a_handoff.py
python -m scripts.data.build_kaggle_bundle
```

Upload `kaggle_stage2_bundle.zip` as a new version of the private Kaggle
dataset `ecs282-stage2-bundle`, then run
`notebooks/stage2_formal_two_gpu_kaggle.ipynb` on Kaggle (GPU T4 x2,
Internet on):

1. Session 1: `SESSION = 1` (main tasks 1–30), Save & Run All, download the ZIP.
2. Upload the two `formal_main-a_gpu*_checkpoint.jsonl` files as a private
   dataset.
3. Session 2: attach that dataset, `SESSION = 2` (main tasks 31–60 and the
   dependent set), Save & Run All. After the normal rounds, a
   quality-fallback round fills what still fails, including the failures of
   session 1. The notebook then merges all parts, verifies both sets, and
   writes `formal_manifest.json` with the SHA-256 values.

The same commands without Kaggle (one GPU, much slower):

```powershell
python -m scripts.data.generate_histories --checkpoint data/stage2/work/main_checkpoint.jsonl --output-cases data/stage2/work/formal_main_cases.jsonl --output-metadata data/stage2/work/formal_main_metadata.jsonl --retry-errors
python -m scripts.data.generate_histories --checkpoint data/stage2/work/main_checkpoint.jsonl --output-cases data/stage2/work/formal_main_cases.jsonl --output-metadata data/stage2/work/formal_main_metadata.jsonl --retry-errors --quality-fallback
python -m scripts.data.generate_histories --dependent-requests data/stage2/history_dependent_requests.jsonl --checkpoint data/stage2/work/dependent_checkpoint.jsonl --output-cases data/stage2/work/formal_dependent_cases.jsonl --output-metadata data/stage2/work/formal_dependent_metadata.jsonl --retry-errors
python -m scripts.data.generate_histories --dependent-requests data/stage2/history_dependent_requests.jsonl --checkpoint data/stage2/work/dependent_checkpoint.jsonl --output-cases data/stage2/work/formal_dependent_cases.jsonl --output-metadata data/stage2/work/formal_dependent_metadata.jsonl --retry-errors --quality-fallback
python -m scripts.data.verify_stage2_histories --cases data/stage2/work/formal_main_cases.jsonl --metadata data/stage2/work/formal_main_metadata.jsonl --base-cases data/stage2/test_no_history_cases.jsonl --gold data/stage2/test_gold.jsonl --expected-tasks 60 --allow-quality-fallback
python -m scripts.data.verify_stage2_histories --cases data/stage2/work/formal_dependent_cases.jsonl --metadata data/stage2/work/formal_dependent_metadata.jsonl --base-cases data/stage2/test_no_history_cases.jsonl --dependent-requests data/stage2/history_dependent_requests.jsonl --gold data/stage2/test_gold.jsonl --expected-tasks 20 --allow-quality-fallback
```
