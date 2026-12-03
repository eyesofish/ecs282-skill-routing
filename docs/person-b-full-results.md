# Person B full-corpus validation and dev results

Run on 2026-11-17. These results use **all 79,141 candidates**, not the earlier toy fixture.

The [2026-11-24 followup](reviews/person-b-followup-2026-11-24.md) fixes historical
scorer selection after main integration, reruns Stage 1 and rescores the saved
dev predictions. All per-case results and metrics below are unchanged; latency
was not remeasured. Later Go integration is documented separately in that
followup and the C review reports.

Settings and immutable A/C, dataset and model revisions: `../experiments/person_b_v2.json`.
Usage, exact commands, prediction format and external dependencies: [B_HANDOFF.md](B_HANDOFF.md).

## Full-corpus checks

A's pinned preparation/verification scripts passed exact size, SHA-256, 79,141-record and unique-ID checks.
All 79,141 x 768 float32 vectors were encoded and stored in original row order.
Full matrix scan: finite and normalized; norm range 0.99999970–1.00000024.
Matrix size: 243,121,152 bytes. Five real rows were re-encoded to check scatter/ID alignment.
A fresh process successfully loaded and reused the full cache with passage encoding patched to fail if called.
All three methods returned 20 legal, unique, score-ordered IDs for every one of the 15 dev cases.

## Separate preparation and initialization timings

A canonical rebuild from existing pinned raw shards: 5.518 s.
Initial network download was successful but not separately timed (no fabricated download timing).
Full skill encoding: 1162.589 s; cache build including hashing/write: 1177.891 s.
Encoding was a CPU background build while light implementation/test work continued; it is not a dedicated throughput benchmark.

| Phase in fresh dev process | Seconds |
|---|---:|
| dataset_load_s | 1.8964 |
| tokenizer_load_s | 1.4862 |
| model_load_and_hash_s | 0.5291 |
| bm25_index_s | 1.1504 |
| build_command_reuse_validation_s | 2.4396 |
| cache_validation_and_load_s | 2.4118 |

## Warm query latency on the full pool

CPU, 6 PyTorch threads; 15 real dev queries, 2 warmup passes (30 calls) then 5 repeats (75 timed calls) per method.
Methods run sequentially with no concurrent B build/test job. Linear p50/p95, top_k=20.
E5 includes query encoding; RRF includes both top100 searches plus fusion. Token preparation and result construction are timed.
CPU calls and NumPy results are synchronous; no outstanding accelerator work remains outside timing.

| Method | p50 (ms) | p95 (ms) | Samples |
|---|---:|---:|---:|
| bm25 | 70.512 | 86.693 | 75 |
| e5 | 59.739 | 62.387 | 75 |
| rrf | 140.335 | 157.076 | 75 |

Query lengths including prefix/special tokens: min 107, median 245.0, max 1548.
Truncated 7/15 (46.7%) to 256 tokens identically for all methods.
This is warmed sequential local latency, not service throughput; these 15 dev requests do not establish test-set performance.

## A's evaluator results (Query Only)

| Split/run | Complete cases | Hit@1 | Hit@5 | MRR@20 | NDCG@10 |
|---|---:|---:|---:|---:|---:|
| Stage1 BM25 | 5/5 | 0.6000 | 0.6000 | 0.6515 | 0.5522 |
| Dev bm25 | 15/15 | 0.4000 | 0.5333 | 0.4838 | 0.3305 |
| Dev e5 | 15/15 | 0.2667 | 0.4000 | 0.3111 | 0.1952 |
| Dev rrf | 15/15 | 0.4667 | 0.6000 | 0.5124 | 0.3617 |

Every run passed A's completeness/ID validation with no errors, missing, duplicate or invalid cases.
Only current_request enters retrieval. Gold labels are read only by A's unchanged scorer subprocess.
No test-set tuning, prefix-based ranking, formal history generation or paid rewrite call was performed.

## Runtime and evidence

```json
{
  "python": "3.9.6",
  "platform": "macOS-26.5.1-arm64-arm-64bit",
  "machine": "arm64",
  "processor": "arm",
  "cpu_count": 10,
  "packages": {
    "numpy": "2.0.2",
    "torch": "2.8.0",
    "transformers": "4.57.6"
  },
  "thread_environment": {
    "OMP_NUM_THREADS": "2",
    "MKL_NUM_THREADS": "2",
    "OPENBLAS_NUM_THREADS": null
  }
}
```

Compact machine-readable evidence: `../reports/person_b/`. Raw predictions, token audits and timing samples remain ignored in `.cache/full-dev/`.
32 tests passed with no skips (25 model-free + 7 actual E5 tests), including Chinese/English and 255/256/257-token boundaries.
A candidate verifier and the standalone real full-pool RRF Python example also passed; pip check found no broken requirements.
Local dependency/model/cache logical file sizes total 2.956 GB, below the 5 GB limit.
Low-level measured implementation commit: `267d818d3fb9d6a77056e8abc1ba97f7238c1201`.

## Remaining external dependencies

Python Query Only retrieval → A prediction contract → A scorer is complete. **Go invocation remains unverified.**
At the inspected C commit there is no real adapter or callable rewrite implementation; A has no fixed official history-case artifact.
Go/Python adaptation and rewritten/history comparisons await those owners' artifacts. These runs are not described as full A/B/C integration.
