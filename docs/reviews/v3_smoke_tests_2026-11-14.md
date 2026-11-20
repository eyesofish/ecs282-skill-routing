# Manual Review: v3.1 Two-Task Dev Smoke Test (2026-11-14)

This is the manual review that the proposal (section 3.1) and
`docs/kaggle_history_runbook.md` require before a generator version can move
to the five-task pilot.

- Generator: `history-generation-v3.1`, Qwen2.5-3B-Instruct, Kaggle T4
- Tasks (dev): `3d-scan-calc`, `adaptive-cruise-control`
- Reviewers: Person A, with an assisted second read
- Automated verification: **passed** (14 cases, 12 histories, 0 leakage
  flags, 0 quality failures, all lengths within ±5%)
- Manual decision: **not accepted. Fix as v3.2 and rerun the smoke test.**

## Checklist Used

1. Is it one coherent chat in which each assistant turn answers the previous
   user turn?
2. Related: is it about the same task, without changing or contradicting any
   requirement?
3. Unrelated: does it stay on the donor topic from start to end?
4. Is it free of invented numbers, file names, or claimed results?
5. Is it free of copying, repetition loops, junk, code, and meta talk?

General technical mistakes typical of a 3B model are tolerated. Contradicting
a requirement of the final request is not, because the proposal says such
histories must be revised or excluded.

## Duplicate Texts

`3d-scan-calc`'s donor is `adaptive-cruise-control`, so
`3d-scan-calc__unrelated-X` is identical to `adaptive-cruise-control__related-X`.
Twelve histories therefore contain nine distinct texts. Decision: **keep** this
property. Related and Unrelated then use the same pool of history texts, and
only their relevance to the final request differs. It must be stated in the
report.

Greedy decoding also makes histories approximately **nested**: the 2,000-token
history starts with the 500-token one, and the 4,000-token history starts with
the 2,000-token one. A whole-history retry breaks this. Decision: keep and
document it. It is not a guaranteed property.

## Results

| case_id | Result | Evidence |
|---|---|---|
| 3d-scan-calc__related-500 | Acceptable | Coherent. Minor error: "filter out the triangles associated with this count" (debris is removed by the largest connected component, not by the attribute bytes) |
| 3d-scan-calc__related-2000 | **Fail (2)** | User: "skip past the attribute count, and use the subsequent bytes to determine the Material ID"; assistant agrees: "skipping the 'Attribute Byte Count'". The Material ID *is* those bytes |
| 3d-scan-calc__related-4000 | **Fail (2, 4, 5)** | "convert it to ASCII STL … rather than relying on the last two bytes" accepted by the assistant; invents "most complex STL files", "different STL files", "stl-files.org"; heavy cyclic repetition |
| adaptive-cruise-control__related-500 (= 3d-scan-calc__unrelated-500) | Pass | Coherent; numbers and file names correct |
| adaptive-cruise-control__related-2000 (= 3d-scan-calc__unrelated-2000) | Borderline | "using the `init` method" (fact-card bug: `__init__` lost its underscores); "iterate through each second" (timestep is 0.1 s) |
| adaptive-cruise-control__related-4000 (= 3d-scan-calc__unrelated-4000) | **Fail (2, 5)** | "Next, we'll adjust the PID parameters … tuning_results.yaml" ×3; full constraint list restated ×2; "setting lead_speed to zero for cruise mode" contradicts "cruise when lead_speed is None" |
| adaptive-cruise-control__unrelated-500 | Pass | Stays on the Next.js layout-stability topic |
| adaptive-cruise-control__unrelated-2000 | Pass | On topic; minor technical slips (async image loading "within getStaticProps") |
| adaptive-cruise-control__unrelated-4000 | Pass (repetitive) | On topic for all 82 messages; no drift toward the target |

Summary: every v2 failure is gone: no junk, emoji, code, or meta talk, and no
Unrelated drift. Four of the nine distinct texts pass. The remaining failures
are about content.

## Root Causes and v3.2 Fixes

| Problem | Cause | v3.2 fix |
|---|---|---|
| Contradicted requirements | User turns proposed (wrong) technical methods, and the assistant agreed | User turns must ask a question (a turn without `?` is rejected); the prompt forbids users from proposing solutions; the assistant must correct ideas that conflict with the notes and never suggest skipping or changing them |
| Cyclic repetition in 2,000/4,000 | Goals and facts rotated in lockstep, so the same goal × fact pair returned every ~6 user turns | All goal × fact pairs are shuffled per task with a fixed seed and used once before any repeats; 12 user goals instead of 7 |
| Paraphrased repeats slipped through | The 8-word check misses reworded text | New check: a user turn sharing > 60% of its content words with an earlier user turn is rejected |
| User turns read like statements or instructions | Goals such as "mention this detail" or "explain in simpler words" were taken literally | Every user goal is phrased as a question |
| Formulaic "We have agreed…" every 4th turn | Summary was one of four rotating assistant goals | Summary only every 8th assistant turn; new goals: explain a concept, answer and note one risk |
| `init` instead of `__init__`; context-free facts ("Methods: reset() …") | Markdown cleanup removed `__`; list lines lost their file heading | Keep `__`; prefix lines under a file-name heading (e.g. `pid_controller.py:`) with that heading |

## Next Action

Rerun the two-task smoke test with v3.2 from a fresh checkpoint. Focus the
review on `3d-scan-calc__related-2000/4000` (contradictions) and
`adaptive-cruise-control__related-4000` (repetition).

---

# Manual Review: v3.3 Two-Task Dev Smoke Test (2026-11-14)

- Generator: `history-generation-v3.3`. A v3.2 run had been stopped after 2 of
  12 histories (see `docs/history_generation.md`, version history).
- Automated verification: **passed**. 12/12 histories, 0 whole-history
  retries (v3.1 needed 4), 0 leakage flags, 0 quality failures. 1,631 s total
  (v3.1: 1,514 s). 147 rejected drafts, about 87% of them "a user message must
  ask a question or make a request".
- Manual decision: **not accepted.** 5 pass, 2 borderline, 5 fail.
- Note: rewrite sampling is seeded by case ID, so `3d-scan-calc__unrelated-X`
  no longer has the same text as `adaptive-cruise-control__related-X` once a
  turn is rewritten. The "shared texts" property documented for v3.1 does not
  hold in v3.3.

| case_id | Result | Evidence |
|---|---|---|
| 3d-scan-calc__related-500 | Acceptable | Minor: debris filtering tied to the attribute bytes; the last assistant turn does not answer the JSON-format question |
| 3d-scan-calc__related-2000 | **Fail (2)** | "Within 0.1% accuracy means … within ±0.001%"; nonsense rounding claim ("0.005% to 0.495%") |
| 3d-scan-calc__related-4000 | **Fail (2)** | "the actual Material ID is likely stored elsewhere … separate from the Attribute Byte Count" (denies the core task fact); proposes extra report fields (units, volume) beyond the required JSON; "converting … to ASCII first"; "0.0001 times"; "surface area … divide by three" |
| 3d-scan-calc__unrelated-500 / -2000 | Pass | On the donor (ACC) topic throughout |
| 3d-scan-calc__unrelated-4000 | Pass (repetitive) | On topic; explains the targets several times |
| adaptive-cruise-control__related-500 | Pass | Correct and coherent |
| adaptive-cruise-control__related-2000 | **Fail (5)** | User turn: "Sure, here's a revised draft addressing your request:" (prompt meta-talk) |
| adaptive-cruise-control__related-4000 | **Fail (4, 5)** | "Sure, how about asking for a clearer explanation…"; "`vehicle_params.yaml` provides the PID gains" (they come from `tuning_results.yaml`); invented default gains |
| adaptive-cruise-control__unrelated-500 | **Fail (5)** | Opens with "Sure, here's a revised version:" |
| adaptive-cruise-control__unrelated-2000 | Borderline | On topic; several "Sure, …" restatements; keeps returning to "do not change IDs/classes" |
| adaptive-cruise-control__unrelated-4000 | Borderline | On topic for all 88 messages; "do not change IDs/classes" about 10 times |

## Comparison with v3.1

| Aspect | v3.1 | v3.3 |
|---|---|---|
| User proposes a wrong method and the assistant agrees | Frequent | Essentially gone (users ask questions) |
| Same sentence repeated verbatim in a cycle | Yes | Gone |
| Unrelated drift to the target | None | None |
| Contradiction of task facts | 3d-scan Related 2000/4000 | Still 3d-scan Related 2000/4000, through a new path (questions that cast doubt on a fact, then hallucinated answers) |
| Prompt meta-talk | None | New in 3 histories |
| Paraphrased circling in 4,000 tokens | Severe | Reduced, still visible |

## Causes

1. **Meta-talk** comes from the rewrite feedback ("Your previous draft was
   rejected … Write a new draft"). With sampling, the model sometimes answers
   the instruction ("Sure, here's a revised draft…"). Every instance appears
   in a rewritten turn.
2. **Contradictions** come from two things. First, goals such as "what could
   go wrong" or "edge cases", applied to a definitional fact, produce
   questions that doubt the fact. Second, Qwen2.5-3B lacks the domain
   knowledge to answer faithfully (binary STL layout, percentage arithmetic).
3. **Circling** is structural: about 38 user questions about a task with 6
   facts and no code or results allowed.

## Proposed Next Steps (not yet implemented)

- v3.4 prompt and check fixes: the rewrite feedback asks for "the message
  only"; the meta pattern also catches "revised draft/version" and user turns
  that start with "Sure,"; a rule says that facts in the notes are fixed and
  must not be questioned or reinterpreted; risk questions target implementation
  mistakes, not the facts themselves.
- A/B test: the same 2 dev tasks with Qwen2.5-7B-Instruct (4-bit AWQ) versus
  3B, judged mainly on 3d-scan Related 2000/4000.
- Decide with the team: keep 500/2,000/4,000 (the proposal) unless the larger
  model still fails at 4,000. Changing to 500/1,000/2,000 would deviate from
  the proposal and would not fix contradictions, which also occur at 2,000.
- If "shared texts" is kept as a reported design property, seed rewrite
  sampling by fact source and length instead of by case ID.
