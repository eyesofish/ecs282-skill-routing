# Real E5 integration and small-fixture latency results

Historical baseline from commit `233045d`. Current full-data results and
the current interface are in `person-b-full-results.md` and `B_HANDOFF.md`.
This report's numbers remain small-fixture measurements only. Current public
method name is `rrf`; baseline caches need explicit rebuilding with schema 2.

Validated locally on 2026-11-14 in `feat/skill-retrieval`. Dependencies were
installed into project `.venv/` only. Model files are in
`.models/multilingual-e5-base/`; downloads, temporary files and runtime caches
are in `.cache/`. All three paths were confirmed ignored by Git before
download. No full dataset was downloaded. Existing workflow configuration was
not modified; no commit, merge or push was performed.

## Model, environment and storage

- Model: `intfloat/multilingual-e5-base`, immutable revision
  `d128750597153bb5987e10b1c3493a34e5a4502a`.
- Download: one `model.safetensors` plus config/tokenizer files, 1,134,354,391
  bytes total. File sizes were checked; repository LFS SHA-256 was checked for
  weights/tokenizer LFS files. Download provenance and checksums are in
  `.cache/e5-download-report.json`; repository metadata is in
  `.cache/e5-repository-metadata.json`.
- macOS 26.5.1, arm64, 10 logical CPUs; inference on CPU, with
  `OMP_NUM_THREADS=2` and `MKL_NUM_THREADS=2`. No accelerator was used.
- Python 3.9.6; NumPy 2.0.2; PyTorch 2.8.0; Transformers 4.57.6;
  SentencePiece 0.2.2. Exact dependency installation report is
  `.cache/dependency-install.json`; the current local resolved package list is
  `.cache/installed-requirements.txt`.
- Measured logical file sizes at completion: `.venv` ~474 MB, `.models`
  ~1,134 MB, `.cache` ~236 MB, total **~1.85 GB**, below 5 GB. OS block
  allocation differs slightly. `.cache/storage-report.json` records bytes.

## Checks actually passed

`unittest discover` passed **26 tests**: 19 algorithm/cache tests and 7 tests
using the actual local E5 model, without tokenizer or encoder replacements in
those integration tests. Real-model tests cover:

- Native tokenizer agreement at 255, 256 and 257 total tokens; Chinese,
  English and overlength multilingual queries.
- `query: ` prefix, two special tokens and right truncation to 256; passage
  prefix and a separate 512-token document limit.
- 768-dimensional finite L2-normalized vectors, batched vs individual
  encodings, padding mask behavior and an independent mean-pooling reference.
- Real vectors written to disk and loaded via memmap, row/typed-ID alignment,
  rejection of reordered/changed-ID data and changed model revision.
- BM25, E5 and Hybrid return contracts, one-based ranks, independent RRF
  formula checks and empty queries that do not invoke E5 query encoding.

Actual boundary samples (`"a " * repetitions`):

| Repetitions | Tokens before | Tokens after | Truncated |
|---:|---:|---:|---|
| 250 | 255 | 255 | false |
| 251 | 256 | 256 | false |
| 252 | 257 | 256 | true |

For this tokenizer `query: ` encodes to `[41, 1294, 12]`; the budget also
includes two special tokens. Counts and flags are in
`.cache/e5-token-boundaries.json`. Word counts are not token budgets: for
example, repeating `hello ` produces a different token count from `a `.

`pip check` reported no broken requirements. `git diff --check` passed.
The installed Python uses LibreSSL 2.8.3, which causes an urllib3 v2 support
warning on Transformers import; offline E5 checks and benchmarks passed. A
new environment should use modern Python/OpenSSL. Transformers also logs an
advisory about separate encode/pad calls, and the deliberate overlength query
test logs the untruncated length before applying the 256-token policy. Only
the truncated IDs are passed to the model; the native-ID comparison passed.

## Small-fixture benchmark only

**These are measurements on 4 synthetic skill rows and 3 short queries, not
79,141 real skills. They establish execution and timing accounting, not
full-corpus performance, retrieval quality or a speed comparison conclusion.**

Each method ran sequentially in its own process: 2 warmup passes (6 calls),
then 20 passes (60 timed samples). `top_k=20`, encoding batch size 2, linear
percentiles. The same 3 queries were repeated in fixed order. Inference query
encoding, token preparation, scoring/ranking and result creation are inside
query latency. Passage encoding and initialization are outside it.

| Method | Warm query p50 (ms) | Warm query p95 (ms) | Samples |
|---|---:|---:|---:|
| BM25 | 0.047 | 0.052 | 60 |
| E5 | 20.612 | 21.546 | 60 |
| Hybrid RRF | 19.593 | 32.945 | 60 |

Hybrid's lower p50 in this run reflects independent measurement variability;
it does not imply fusion accelerates dense retrieval.

Initialization was measured separately:

| Run | Tokenizer load/import (s) | Model load + file hashing (s) | BM25 index (ms) | Dense validation/load (ms) |
|---|---:|---:|---:|---:|
| BM25 | 3.101 | n/a | 2.589 | n/a |
| E5 | 3.041 | 0.962 | n/a | 10.582 |
| Hybrid | 3.208 | 0.975 | 2.497 | 13.823 |

The separate offline build encoded 4 passages and wrote the cache in
**73.603 ms**; model load and tokenizer load were separate (0.982 s and
3.185 s respectively). Matrix size is 12,288 bytes (4 x 768 x float32).
The cache directory is deliberately named `.cache/e5-toy-only/`; its manifest
has four rows and cannot be loaded as a full-corpus cache.

Full per-call timing/token audit and environments:

- `.cache/bm25-toy-benchmark.json`
- `.cache/e5-toy-benchmark.json`
- `.cache/hybrid-toy-benchmark.json`
- `.cache/e5-toy-build.json`

## Optional small-fixture smoke run with the current CLI

These commands exercise the current implementation on the old toy fixture;
they do not reproduce the historical numbers exactly after implementation
changes. For current full-data reproduction use [retrieval-usage.md](retrieval-usage.md).
Run from the repository root. The wrapper requires project `.venv` Python,
forces local project cache/temp locations and offline Hugging Face operation.

```sh
export SKILL_E5_MODEL_DIR="$PWD/.models/multilingual-e5-base"
export SKILL_E5_REVISION=d128750597153bb5987e10b1c3493a34e5a4502a
.venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v
.venv/bin/python -B -m scripts.project_python -m pip check

.venv/bin/python -B -m scripts.project_python -m skill_retrieval.cli build-cache \
  --data tests/fixtures/skills.json --model-dir "$SKILL_E5_MODEL_DIR" \
  --revision "$SKILL_E5_REVISION" --batch-size 2 --threads 2 --cache .cache/e5-toy-only --rebuild-cache \
  --output .cache/e5-toy-build.json

.venv/bin/python -B -m scripts.project_python -m scripts.benchmark \
  --data tests/fixtures/skills.json --queries tests/fixtures/queries.json \
  --model-dir "$SKILL_E5_MODEL_DIR" --revision "$SKILL_E5_REVISION" \
  --batch-size 2 --threads 2 --cache .cache/e5-toy-only --method rrf \
  --warmup 2 --repeats 20 --output .cache/hybrid-toy-benchmark.json
```

Repeat the last command sequentially with `bm25` and `e5` and distinct output
files. Without the two `SKILL_E5_*` variables, the 7 real-model tests skip
explicitly. The historical baseline had 19 model-free tests; the current suite
now has 31 model-free tests plus those 7 integration tests (38 total after #6/#7).

At this historical baseline those checks were pending. The later
[full-corpus report](person-b-full-results.md) records the completed data,
cache and dev evaluation work. Current remaining A/C dependencies are listed
in [B_HANDOFF.md](B_HANDOFF.md); this old small-fixture report is not the
current completion checklist.
