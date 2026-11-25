# Provisional Development Cases (v3.3, 15 dev tasks)

**Temporary data for development only. Do not report any result computed on
these files.** They will be replaced when the final history generator (model
and prompt) is chosen and frozen.

## Purpose

Person C needs cases *with* conversation history to build and debug Fixed
Window and Query Rewriting before the final histories exist. These files give
the full condition matrix for the 15 development tasks in exactly the final
format, so code written against them will work unchanged on the final
420-case test file.

## Files

| File | Who uses it | Contents |
|---|---|---|
| `dev15_v3.3_cases.jsonl` | **Person C** (and B for testing) | 105 cases = 15 dev tasks × 7 conditions (`no-history`, `related-500/2000/4000`, `unrelated-500/2000/4000`). Same schema as `contracts/v1/case.schema.json`. No answer fields |
| `dev15_v3.3_metadata.jsonl` | Person A only | Target and actual token counts, model, seed, retries, timing for the 90 generated histories |
| `dev15_v3.3_verification.json` | Person A only | Strict verifier report. Its review list names gold skills, so **B and C must not read it** |

Gold labels for these cases are the dev gold labels in `data/stage2/dev_gold.jsonl`
(Person A's evaluator only).

## How They Were Made

- Generator `history-generation-v3.3`, Qwen2.5-3B-Instruct (pinned revision),
  run on Kaggle with two T4 GPUs on 2026-11-18
  (`notebooks/stage2_dev15_two_gpu_kaggle.ipynb`).
- 90/90 histories succeeded. Two of them
  (`exoplanet-detection-period__unrelated-4000`,
  `spring-boot-jakarta-migration__related-4000`) needed a second run and
  succeeded at attempt 3.
- 3.55 GPU hours in total (about 1.8 hours of real time on two GPUs). Peak
  memory per process 6.5 GB.

## What Was Checked (all passed)

- 105 cases, 15 tasks, 15 cases per condition.
- Lengths (Qwen tokenizer, content only) within ±5%: 500 → 475–525,
  2,000 → 1,906–1,998, 4,000 → 3,800–3,944.
- `current_request` identical to the source; no answer fields in any case.
- History starts with `user`, ends with `assistant`, and roles alternate.
- Automated quality checks: 0 leakage flags, 0 failures (junk, emoji, code,
  copying, repetition, Unrelated drift).

## Known Problems (why this is not the final data)

Manual inspection found the same weaknesses as the v3.3 smoke review
(`docs/reviews/v3_smoke_tests_2026-11-14.md`):

| Problem | How often | Cause |
|---|---|---|
| Prompt meta-talk, e.g. "Sure, here's a revised draft…" | 13 of 90 histories | When a draft is rejected, the rewrite instruction is sometimes answered as if it were the conversation |
| User turns opening with "Sure, …" | 257 of 2,050 user turns (13%) | The 3B model confuses the user and assistant roles |
| User turns that sound like the assistant ("I'd love to help… How can I assist?", "What aspect confuses you?") | about 30 turns, often the first one | Same as above |
| Assistant answers that do not match the question, or wrong technical details | occasional | Limited knowledge of the 3B model |
| Related histories mention words that also appear in gold skill names (e.g. "pid controller", "spring security 6") | 11 histories | These words come from the task request itself, which is the source of the facts. Not answer leakage, but it will be noted in the report |

Unrelated histories share text with their donor task's Related history only
up to the first rewritten turn, so treat them as independent texts.

## Style Baseline

`dev15_v3.3_style_report.json` counts the problems above with
`scripts/data/history_style_report.py` (narrower patterns than the first
manual scan): meta-talk in 10 histories, prompt echo in 1, lists in 6; 264 user
turns opening with an acknowledgement, 19 that sound like the assistant; a bad
first user turn in 58 of 90 histories; 63% of user turns open with "Could you"
or "Would you". The v3.4 dev15 run is compared against these numbers.

## Planned Replacement

v3.4 prompt and check fixes (meta-talk, "Sure," openings, role confusion), a
comparison of candidate generator models on these dev tasks, then a frozen
configuration that generates both the final dev histories and the 420 test
cases. See `docs/history_generation.md`.
