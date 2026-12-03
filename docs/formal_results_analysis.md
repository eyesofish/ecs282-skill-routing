# Formal Results: Receiver-Side Check and Error Analysis (Person A)

Working notes for the main-experiment section. These notes cover the formal
release `formal-retrieval-117b1c8` (data and scorer `117b1c8`, runner `7353aed`).
They are not report prose.

## 1. Receiver-side reproduction (2026-12-02)

| Check | Result |
|---|---|
| Release files (`formal-{main,diagnostic}.{csv,zip}`) | SHA-256 match the release page |
| `run_config.json` `input_sha256` (18 runs) | main `a50b36d9…` = `data/stage2/test_cases.jsonl`; diagnostic `adee5504…` = `data/stage2/test_dependent_cases.jsonl` |
| `candidates_sha256` | `c687c3af…` = local `data/processed/candidates.jsonl` |
| `predictions.jsonl` ↔ `query-audit.jsonl` | same `case_id` set in all 18 runs; 20 distinct IDs per prediction |
| Strict re-scoring (`evaluate_predictions.py --incomplete-policy error` at `117b1c8`) | 3,780 + 720 success; aggregates equal the CSVs; per-case equal to `scores/` except NDCG@10 float summation noise (≤ 1.1e-16) |
| `analyze_runs.py` (seed 282, 10,000 bootstrap samples) | tables equal the delivered `analysis.md` except third-decimal display rounding (e.g. `-0.000` vs `+0.000`) |

Local outputs (Git-ignored) are in `reports/formal-117b1c8/`: per-run evaluator
reports in `scores/`, `{main,diagnostic}-analysis.{json,md}` and
`{main,diagnostic}-per_case.csv`.

Reproduce:

```bash
for co in main diagnostic; do
  cases=data/stage2/test_cases.jsonl
  [ $co = diagnostic ] && cases=data/stage2/test_dependent_cases.jsonl
  for m in bm25 e5 rrf; do for s in query_only fixed_window query_rewriting; do
    python -m src.evaluation.evaluate_predictions --cases $cases \
      --gold data/stage2/test_gold.jsonl \
      --predictions DELIVERY/$co/$m/$s/runner/predictions.jsonl \
      --candidates data/processed/candidates.jsonl --incomplete-policy error \
      --output reports/formal-117b1c8/scores/$co-$m-$s.json
  done; done
  python -m src.analysis.analyze_runs --reports reports/formal-117b1c8/scores/$co-*.json \
    --cases $cases --gold data/stage2/test_gold.jsonl --seed 282 --bootstrap-samples 10000 \
    --output-json reports/formal-117b1c8/$co-analysis.json \
    --output-md reports/formal-117b1c8/$co-analysis.md \
    --output-csv reports/formal-117b1c8/$co-per_case.csv
done
python scripts/analysis/plot_formal_results.py \
  --main reports/formal-117b1c8/main-analysis.json \
  --diagnostic reports/formal-117b1c8/diagnostic-analysis.json \
  --out-dir reports/formal-117b1c8/figures   # needs matplotlib
```

## 2. Figures

- `figures/main-paired-delta.pdf`: ΔMRR@20 against the same task's no-history
  case, per condition × strategy × retriever, with 95% bootstrap intervals
  (n = 60 tasks).
- `figures/diagnostic-recovery.pdf`: mean MRR@20 per condition for each strategy
  and retriever on the dependent requests (n = 20 tasks per point).

## 3. Findings to check before writing

### 3.1 Query Only is a working control

Query Only rankings are identical across all seven main conditions (paired
difference exactly 0 in every cell). This matches the 1,080/1,080 ordered-rank
check in the release.

### 3.2 Fixed Window rarely sees history in the main cohort

The main requests are long: median 417.5 query tokens before truncation, against a
256-token budget. Query Only and Fixed Window both truncate 75% of no-history
queries. For `related-4000`, the BM25 Fixed Window effective query equals the
no-history query in **45/60 tasks**. In only about 15 tasks does any history
enter the window. The near-zero Fixed Window deltas therefore say little about
how history affects retrieval. Report the 15-task subset or state this limit.

In the diagnostic cohort, the dependent requests are short and no Fixed Window
query was truncated, so history does enter the window there.

### 3.3 Rewriting is best overall but loses ground when history is added (main)

- With no history, Query Rewriting improves over Query Only (BM25 MRR@20 0.588 vs
  0.467). Query Rewriting is the best strategy for every retriever.
- Against the same task's no-history rewrite, history-conditioned rewrites are
  worse more often than better: BM25 71 worse / 27 better / 262 equal pairs, E5
  94 / 51 / 215, RRF 85 / 40 / 235 (360 task-condition pairs each).
- The largest drops are for related histories. The RRF ΔMRR@20 for related-500
  is −0.074. For unrelated-500 it is −0.006.
- Rewrites grow with history. Mean words per rewrite: no-history 19.8,
  related 24.6–25.3, unrelated 20.3–22.6.

**Mechanism seen in the cases: specification crowding.** With history, the
rewrite copies output requirements from the conversation (file names, numeric
tolerances, report formats) and drops tool-level terms that match skill
descriptions.

- `multilingual-video-dubbing` (RRF): no-history rewrite "multilingual video
  dubbing with TTS segments, LUFS loudness normalization, …" puts a core gold
  skill at rank 1. The unrelated-500 rewrite adds "48kHz mono … ITU-R BS.1770-4 …
  within 10ms start and 0.2s drift, produce report.json" (rank 9). The
  related-500 rewrite loses all gold ffmpeg/TTS skills from the top 20.
- `jpg-ocr-stat` (RRF): the no-history rewrite contains "pytesseract Tesseract"
  (rank 1). The history rewrites drop the tool names and add "stat_ocr.xlsx,
  two decimal places, sorted by filename" (ranks 2–5).

**Counter-case: history adds technique terms.** In `mars-clouds-clustering`
(RRF), the history rewrites add "custom shape_weight distance metric,
parallelization", which matches the gold skills `custom-distance-metrics` and
`parallel-processing` (rank 6 → 1). The unrelated-500 rewrite gains as well,
so part of the change is rewrite variance, not information from the history
(each case is rewritten independently).

**Caveat for the write-up:** each case's rewrite is a separate DeepSeek call, so
a paired delta mixes the effect of history with the variance between rewrite
calls. The unrelated-history cells give a rough upper bound on that variance.

### 3.4 Diagnostic: history is necessary, and rewriting recovers most of it

- The dependent request alone almost never retrieves a gold skill: Query Only
  MRR@20 is 0.003 (BM25), 0.004 (E5) and 0.050 (RRF).
- Query Rewriting with related history reaches about 0.52–0.54 (BM25, RRF) at
  every length. E5 recovers less (0.26–0.33).
- Fixed Window recovers part of the gap and peaks at 2k (BM25 0.31, RRF 0.42). It
  drops at 4k for BM25 and RRF, which is consistent with required facts falling
  outside the 256-token window.
- Interpret these numbers together with the fallback note: 54/60 diagnostic
  histories used the quality fallback, and in 50 of them the missing detail was
  appended verbatim. The verbatim cue makes recovery easier than in a natural
  conversation.

## 4. History quality review

See `docs/reviews/formal_histories_review.md` (18 fixed samples): 5 ok, 12 minor,
1 bad (`energy-ac-optimal-power-flow__dependent-related-500__v1`, a prompt leak in
a user turn). No case was excluded.
