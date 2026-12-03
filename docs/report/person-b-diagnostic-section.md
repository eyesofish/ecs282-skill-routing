# History dependent retrieval and diagnostic error analysis

English contribution for [issue #24](https://github.com/eyesofish/ecs282-skill-routing/issues/24)
and the report/deck in [PR #22](https://github.com/eyesofish/ecs282-skill-routing/pull/22).
Prepared against report commit `8764054da9b7feed30628cf1610bc167c17f4786`
and A's diagnostic design at `1bb0d6673d9fe80594f02b68847927f18dcb05f0`.
The methods and slide 7 wording below are ready to integrate. Final diagnostic
counts, run IDs, metrics, saved rewrites and observed rank changes await the
frozen handoff in [#21](https://github.com/eyesofish/ecs282-skill-routing/issues/21).
No formal diagnostic outcome is asserted here.

## Report subsection

### History dependent diagnostic requests

The main evaluation holds the final request fixed and complete while changing
the preceding conversation. Its separate diagnostic cohort asks whether a
router can recover information that is absent from the latest request. For
each selected task, a dependent request replaces explicit task details with
references to earlier turns. The omitted facts are copied from the original
request, and the relevance judgments remain those of the same task. The
diagnostic design targets 20 held-out tasks, each with no history and related
histories of 500, 2,000 and 4,000 tokens: 80 planned cases. These are design
counts; accepted counts and generation failures must be reported separately.

For example, the Azure request asks the assistant to check a setup for “the
two problems we discussed.” The original task identifies those problems as
BGP route oscillation and route leaks in an Azure Virtual WAN network. Other
omitted facts specify routing inputs, constraints on candidate fixes and the
output path. A's generator is configured to place every required fact in
early user turns and record its message position. Generation and checkpoint
validation must establish that the actual accepted history contains the
correct facts; the configuration alone does not establish this. This example
explains the diagnostic construction and supplies no observed rewrite or
retrieval result.

### Comparisons within a retriever

For each task and history condition, Query Only receives the dependent
request alone. Fixed Window retains the current request first, then fills
the remaining budget with recent history in chronological order. Query
Rewriting uses the conversation and current request to produce a
self-contained query. Each saved rewrite is reused unchanged across BM25,
E5 and RRF. Within a retriever, the candidate library, task labels, cases and
ranking settings remain fixed as the input strategy changes.

All retrieval inputs use B's E5 tokenizer and the same 256-token budget,
including `query: ` and special tokens. The window also budgets its role
labels and separators. If the current request alone exceeds the budget, B
right-truncates it and no history is added. The raw constructed query,
effective text, token counts before and after truncation, and truncation flag
must accompany each prediction. An important fact can be outside the window,
or present in a raw rewrite but removed by final truncation; these are
different failure mechanisms.

We score each strategy–retriever run with A's evaluator. Hit@1, Hit@5 and
MRR@20 use the task's core gold skills; NDCG@10 uses graded relevance. For
each retriever and history length, paired task comparisons use
`dependent-no-history` as the baseline. Main and diagnostic cohorts are
analyzed separately. The dependent Query Only text is identical across its
four conditions, so its effective query and ranking should also be
identical; this is an experimental consistency check. Prediction errors,
invalid outputs and missing cases must be exposed alongside the actual and
expected counts, using the same documented scoring policy across runs.

### Diagnostic results and error analysis

**Pending frozen predictions.** Report the actual task counts, case-file
SHA-256, code/model/scorer versions and all nine run IDs with the result
table. Do not substitute the 105-case provisional dev rehearsal, the
15-task Query Only baseline, or generation acceptance rates for diagnostic
retrieval results.

After predictions are finalized, join cases, query audits, predictions and
gold for analysis. For each representative case, show the original complete
request, the dependent request, the relevant history fact and its location,
the actual saved rewrite, the effective query for each strategy, and the
first core gold skill's rank. Mark an absent skill as “outside top 20”; do
not infer its exact rank from a top-20 prediction. Gold is used for this
post-retrieval analysis and scoring only, never to construct queries or
rank candidates.

Inspect improvements and regressions as well as unchanged cases. Distinguish
facts recovered correctly, required facts omitted, unsupported facts added,
facts lost at the window/truncation boundary, and retrieval failures despite
a faithful query. Assign an explanation only when the actual history and
query audit support it. A change in rank alone does not establish its cause,
and a required file path need not be sufficient to identify a skill. If a
type of error is absent from the inspected cases, report that observation
with its sample size rather than claiming that the method prevents it.

## Slide 7

**Title:** The diagnostic experiment

**Subtitle:** 20 tasks · 80 planned cases

**Current request excerpt**

> “…check the setup for the two problems we discussed…”

**Facts omitted from the latest request**

- Azure Virtual WAN and BGP routing.
- Route oscillation and route leaks.
- Routing inputs and constraints on candidate fixes.

**Comparison:** Same task and retriever; change whether earlier facts can
reach the retrieval query.

**Footer:** Illustrative request; accepted counts and retrieval results
await the frozen diagnostic cohort.

**Speaker notes, approximately 60 seconds**

“The main experiment uses a final request that is already complete. This
diagnostic asks what happens when the latest message depends on earlier
turns. Here the user says ‘the two problems we discussed.’ In the original
task, those problems are BGP route oscillation and route leaks in an Azure
Virtual WAN network. Those facts are recorded as information that the
accepted history must contain. Query Only cannot recover them from the
latest message itself. Fixed Window can expose them if they survive its
256-token budget. Query Rewriting can restore them if the rewrite accurately
uses the earlier turns. Neither outcome is guaranteed. We compare these
strategies within the same retriever and task, then inspect the actual
queries and ranks. The design calls for 20 tasks and four conditions, or
80 cases. We will report the accepted counts and results after validation.”

## Slides 15 and 16 after the frozen handoff

Keep the current pending-results wording until artifacts are available.

Slide 15 should show the three strategies within each retriever, separated
by history length, with Hit@1, Hit@5, MRR@20 and NDCG@10. Include actual
success/expected counts and a compact run-ID mapping in the notes. Compare
each related condition with the same tasks' dependent-no-history baseline.
Do not pool the three related lengths as independent tasks.

Slide 16 should show one scored case with the dependent request, the exact
saved rewrite, and the first core gold rank for all three strategies under
a fixed retriever. Include the effective query when truncation changes the
text. Identify the restored or missing fact using the real history; the
Azure example is a possible choice only if its frozen audit supports the
point being made. Report a counterexample in the notes when the inspected
cases contain one. No synthetic rewrite or invented rank belongs here.

## Handoff and evidence needed

| Artifact | Purpose |
|---|---|
| Frozen cases, SHA-256 and generator commit/config | Identify the accepted diagnostic cohort and required facts |
| Accepted/rejected counts and checkpoint/rejection logs | Separate planned, generated and validated samples |
| Nine prediction files, query audits and `run_config.json` files | Match case IDs, run IDs, effective queries and ordered top-20 IDs |
| Frozen raw rewrite source and its configuration | Reuse and inspect the same rewrite across all retrievers |
| A's corresponding gold, scorer and paired-analysis version | Score and interpret finalized predictions consistently |

C coordinates formal generation, nine-run execution and first result tables
under #21. B prepares this interpretation and can independently inspect the
failed dev15 history after Fan delivers its ZIP, actual commit and retry
command. No ZIP or checkpoint link was present in #21 at this preparation
point; that rerun remains dependent on the handoff. Do not regenerate it with
another model or change generation rules based on held-out retrieval results.

The shared PPTX remains maintained in #22. This text is intended for direct
integration into that source, avoiding a second diverging deck. It does not
create a separate Slides or Docs copy.

## Sources

- [A's reviewed dependent requests](https://github.com/eyesofish/ecs282-skill-routing/blob/1bb0d6673d9fe80594f02b68847927f18dcb05f0/data/stage2/history_dependent_requests.jsonl)
- [A's dependent generation and validation](https://github.com/eyesofish/ecs282-skill-routing/blob/1bb0d6673d9fe80594f02b68847927f18dcb05f0/scripts/data/generate_histories.py)
- [A's separate diagnostic baseline](https://github.com/eyesofish/ecs282-skill-routing/blob/1bb0d6673d9fe80594f02b68847927f18dcb05f0/src/analysis/analyze_runs.py)
- [C's actual window construction](https://github.com/eyesofish/ecs282-skill-routing/blob/cc8bfa008ba689abe1e2d10bf99c07df8ef56bf1/internal/runner/bm25_bridge.py)
- [Report and presentation source](https://github.com/eyesofish/ecs282-skill-routing/tree/8764054da9b7feed30628cf1610bc167c17f4786/report)
