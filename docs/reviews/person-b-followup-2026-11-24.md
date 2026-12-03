# Person B scoring and C review followup

2026-11-24, Pacific time. This followup resolves the scorer-selection review
on B PR #17 and independently checks C PR #16's startup-diagnostic correction.
No formal held-out experiment or new latency benchmark was run.

## Historical scoring uses the historical evaluator

The former `scripts.run_stage1.score()` set `PYTHONPATH` to A's exported
snapshot but launched `python -m` from the current repository. Python searches
that working directory first, so the current `src` replaced the intended
historical evaluator. `run_dev_experiments` shares this helper.

The helper now resolves all input/output paths before changing directories,
launches from the selected A snapshot, and reads its output as UTF-8. A
snapshot failure propagates; it does not fall back to current scoring. A's
evaluator and metrics are unchanged.

Two subprocess regressions cover conflicting importable evaluators, relative
paths, Unicode `≤`, output placement, and a selected evaluator that exits
with an error. Both tests fail against the old helper and pass after the fix.
The tests use small synthetic modules and need no model or dataset.

The actual evaluator/metrics bytes were also checked against A commit
`5b8d18727e4a0f7bd909c9c8f086f26305a8467b`. With its five original Stage 1
cases and smoke predictions, current scoring rejects all five; the selected
historical evaluator accepts 5/5 with all four metrics equal to 1.0. Both
evaluators were available during this check. This reproduces the reviewer's
version distinction with actual A implementations, independently of the
synthetic regression.

Real BM25 was rerun on all 79,141 candidates for the five historical Stage 1
cases: 5/5 successful, no error/missing/invalid/unexpected cases. The saved
15-dev predictions for all three methods were rescored with the corrected
helper. Aggregate metrics **and every per-case result are unchanged** from
the original historical evaluations:

| Run | Success/expected | Hit@1 | Hit@5 | MRR@20 | NDCG@10 |
|---|---:|---:|---:|---:|---:|
| Stage 1 BM25, new retrieval | 5/5 | 0.600000 | 0.600000 | 0.651515 | 0.552232 |
| Dev BM25, saved predictions | 15/15 | 0.400000 | 0.533333 | 0.483838 | 0.330521 |
| Dev E5, saved predictions | 15/15 | 0.266667 | 0.400000 | 0.311111 | 0.195244 |
| Dev RRF, saved predictions | 15/15 | 0.466667 | 0.600000 | 0.512381 | 0.361734 |

These remain dev **Query Only** results under the historical pin. They are
not formal history/test results. Existing latency numbers were not remeasured.

Reproduce the selection regression and Stage 1 retrieval with existing local
resources:

```sh
.venv/bin/python -B -m scripts.project_python -B -m unittest tests.test_pinned_scoring -v
.venv/bin/python -B -m scripts.project_python -B -m scripts.run_stage1
```

After preparing the documented A snapshot and full cache,
`scripts.run_dev_experiments` uses the same corrected helper for a complete
dev retrieval/benchmark rerun. This followup instead rescored the existing
`.cache/full-dev/{bm25,e5,rrf}-predictions.jsonl` files, preserving the earlier
benchmark evidence. Call `score()` with the snapshot's
`data/stage2/dev_no_history_cases.jsonl`, those prediction files, its
`data/stage2/dev_gold.jsonl`, and a fresh output path.

## C PR 16 startup diagnostics

C's new commit `cc8bfa008ba689abe1e2d10bf99c07df8ef56bf1` changes only the
bridge's exception reporting and its deterministic regression, compared with
the reviewed `a5523d0`. It is equivalent to B's already validated correction:
print the traceback while the protocol is open, then exit 1. Normal query,
ranking, cache validation and rewrite logic are unchanged.

The new C head was checked in the existing isolated checkout. All 170 Python
tests, Go tests and Go vet pass. Its actual Go CLI was rebuilt and run with
the existing real B worker, model and full candidate library:

| Negative cache | Method | Exit | Required root cause in stderr | Completed run config |
|---|---|---:|---|---|
| Correct manifest, empty matrix | E5 | 1 | `cache matrix is incomplete or corrupt; explicitly rebuild` | Absent |
| Wrong ID digest, linked full matrix | RRF | 1 | `cache identity mismatch; explicitly rebuild` | Absent |

The valid 79,141 × 768 cache's manifest bytes, matrix size and modification
time are unchanged. The negative fixtures link the valid matrix or use an
empty file; no full matrix copy or re-encoding is needed. Both error roots
survive actual Go EOF/worker-abort handling.

The earlier nine-run, 945-prediction / 18,900-position parity verification
remains the normal-path evidence at `a5523d0`; it was not rerun for a change
confined to exception handling. The new-head tests and two real negative
checks above are this followup's verification. B's historical scorer fix does
not change C's separate strict-scoring path.

## Checks and evidence

| Check | Actual result |
|---|---|
| B integration, Python 3.11 without model opt-in | 192 discovered: 185 passed, 7 real-E5 tests skipped |
| Original Python 3.9 model environment | 7 real-E5 tests plus both new scoring regressions passed, 9/9 |
| C PR #16 Python at `cc8bfa0` | 170/170, no skips |
| C PR #16 Go tests and vet | Passed |
| C PR #16 actual damaged-cache checks | 2/2 passed |
| Historical A scorer distinction | Actual snapshot 5/5; current scorer rejects the same five |
| Real full-pool Stage 1 BM25 | 5/5 |
| Saved dev rescoring | Three methods × 15/15; aggregate and per-case results unchanged |

All seven skipped model tests were executed separately; there are 192 unique
test cases in the B integration suite, not 201. Python 3.11.18 handles the
current coordinator/tests and original Python 3.9.6 handles E5. Go 1.22.12
uses the existing macOS external-link workaround. No new dependencies,
models, raw data, passage embeddings or paid API calls were required.

Compact results: [followup-2026-11-24.json](../../reports/person_b/followup-2026-11-24.json).
Full local logs, rescores and negative fixtures are ignored under
`.cache/revision-followup/`.

Report work for #24 is separate from these verification results:
[English diagnostic subsection and slide text](../report/person-b-diagnostic-section.md).
It leaves formal counts, run IDs, metrics and observed examples pending #21.
