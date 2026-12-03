# Prepare and run Person B retrieval

This is the current operating guide for `feat/skill-retrieval`. For directory
ownership see [the project guide](PROJECT_GUIDE.md); for C's Python interface
see [B_HANDOFF.md](B_HANDOFF.md); for semantics see [the retrieval contract](skill-retrieval.md).
Actual full-data measurements are in [the full results report](person-b-full-results.md).
Commands below run from `/Users/serena/Documents/282`. Downloads are setup
steps, not actions performed just by reading this guide.

## 1. Prepare a project-local environment

Use Python 3.11 or 3.12 for a new shared A/B/C environment; C's integration
scripts require this version. The original B run used an existing Python
3.9.6 environment. Requirements are bounded ranges, not a lockfile;
the recorded resolved versions are in the full results report.

```sh
cd /Users/serena/Documents/282
git check-ignore -v .venv/ .models/ .cache/
mkdir -p .cache/tmp .cache/pip .cache/pycache .cache/huggingface .models
export TMPDIR="$PWD/.cache/tmp"
export PIP_CACHE_DIR="$PWD/.cache/pip"
export PIP_CONFIG_FILE=/dev/null
export PYTHONPYCACHEPREFIX="$PWD/.cache/pycache"
export XDG_CACHE_HOME="$PWD/.cache/xdg"
export HF_HOME="$PWD/.cache/huggingface"
export TORCH_HOME="$PWD/.cache/torch"
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
```

Packages stay in `.venv/`; downloads and temporary files stay in `.cache/`.
The validated local setup including raw data and vectors occupied about 2.96 GB.
Platform-dependent wheels can differ; retain the agreed 5 GB limit for this workspace.
Do not replace an existing working environment just to read or review the
project. Cached embeddings identify resolved software versions as well as
model settings; a different environment may require an explicit cache rebuild.

## 2. Obtain the pinned E5 model

The recorded revision is `d128750597153bb5987e10b1c3493a34e5a4502a`, not a
moving `main` alias. Save metadata for that exact revision, then use the
repository downloader. It selects the six required files, including one
safetensors weight set, and verifies their sizes and available LFS SHA-256.
The recorded model download totals 1,134,354,391 bytes (~1.13 GB).

```sh
export MODEL_REVISION=d128750597153bb5987e10b1c3493a34e5a4502a
.venv/bin/python -B - <<'PY'
import json
import os
import urllib.request
from pathlib import Path

revision = os.environ["MODEL_REVISION"]
url = "https://huggingface.co/api/models/intfloat/multilingual-e5-base/revision/" + revision + "?blobs=true"
with urllib.request.urlopen(url, timeout=60) as response:
    metadata = json.load(response)
assert metadata["sha"] == revision
Path(".cache/e5-repository-metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
PY
.venv/bin/python -B -m scripts.download_e5
```

This network setup step runs outside the offline wrapper. Once model files
exist, runtime uses `local_files_only=True`; it never implicitly downloads
weights or substitutes another model. The downloader requires the metadata
file from the preceding command. Do not run it again merely to search.

## 3. Rebuild and verify A's complete candidate library

The snapshot helper exports A/C artifacts from the immutable commits recorded
in [the experiment configuration](../experiments/person_b_v2.json). It does
not merge either branch. If those Git objects are absent, fetch origin first.

```sh
.venv/bin/python -B -m scripts.project_python -m scripts.snapshot_teammates
.venv/bin/python -B -m scripts.project_python \
  .cache/teammates/a/scripts/data/prepare_eval_core.py \
  --raw-dir .cache/dataset/raw --output .cache/dataset/candidates.jsonl \
  --metadata .cache/dataset/built-manifest.json
.venv/bin/python -B -m scripts.project_python \
  .cache/teammates/a/scripts/data/verify_candidate_library.py \
  --candidates .cache/dataset/candidates.jsonl --raw-dir .cache/dataset/raw \
  --metadata .cache/teammates/a/data/manifests/eval_core_hard.json
```

A's preparation script explicitly downloads pinned source files via urllib;
the wrapper's Hugging Face offline flags do not disable that explicit step.
Verification must report 79,141 records and unique IDs, with candidate SHA-256
`c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357`.
The actual input fields are `skill_id`, `name`, `description`, `body`.
The four synthetic fixture records are not a substitute for this library.

## 4. Build or reuse the full E5 cache

```sh
.venv/bin/python -B -m scripts.project_python -m scripts.build_full_cache
```

This uses name + newline + description, CPU, 6 PyTorch threads and batch size
32. E5 passage inputs are right-truncated at 512 tokens including prefix and
special tokens. Body is retained for data identity but not indexed.
The cache lives in `.cache/full-e5/`; its 79,141 x 768 float32 matrix is
243,121,152 bytes (~232 MiB). Encoding batches are grouped by text length,
then scattered back to original corpus rows.

Matching builds reuse the cache. The full build helper additionally performs
five-row re-encoding QA; ordinary cache loading performs no passage encoding.
Stale, corrupt or incomplete caches raise an error rather than rebuilding
silently. For an intentional rebuild, use the general CLI explicitly:

```sh
.venv/bin/python -B -m scripts.project_python -m skill_retrieval.cli build-cache \
  --data .cache/dataset/candidates.jsonl --model-dir .models/multilingual-e5-base \
  --revision d128750597153bb5987e10b1c3493a34e5a4502a \
  --cache .cache/full-e5 --batch-size 32 --threads 6 --rebuild-cache \
  --output .cache/full-cache-rebuild.json
```

An atomic rebuild temporarily needs another matrix's disk space. Do not
rebuild concurrently with readers. Cache identity covers content/order/IDs,
model files/revision and text/encoding settings; changed identities require
rebuilding. A rebuild command alone does not regenerate benchmark reports.

## 5. Search or integrate with C

```sh
.venv/bin/python -B -m scripts.project_python -m examples.person_b_search \
  --method rrf --query 'Calculate mass from a mesh and material density'
```

Use `bm25`, `e5`, or `rrf`. BM25 needs only the local E5 tokenizer and the
candidate library; E5/RRF additionally need the weights and matching vector
cache. The minimal Python object is `SkillSearch`, documented with full
initialization and response examples in [B_HANDOFF.md](B_HANDOFF.md).

C owns input strategy, rewriting and any rewriter fallback. B receives one
final query, applies the shared 256-token policy and returns original ordered
IDs plus effective text and truncation information. A owns independent labels
and scoring. C's proposed request response is distinct from A's prediction
schema; do not forward it to A unchanged or relabel C's mock output as real.
Go/Python transport is C's work and remains unverified at the inspected commit.

For custom input records, the general CLI supports a top-level `--field-map`,
for example `'{"skill_id":"id","name":"title","description":"text","body":"content"}'`.
Do not apply that example mapping to A's already canonical fields.

## 6. Run tests and the recorded Python experiment

Model-free tests require installed NumPy. Without the opt-in model variables,
31 tests pass and the 7 real-model tests skip explicitly:

```sh
.venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v
```

To run all 38 tests with actual E5, then Stage 1 and the dev comparison:

```sh
export SKILL_E5_MODEL_DIR="$PWD/.models/multilingual-e5-base"
export SKILL_E5_REVISION=d128750597153bb5987e10b1c3493a34e5a4502a
.venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v
.venv/bin/python -B -m scripts.project_python -m scripts.run_stage1
.venv/bin/python -B -m scripts.project_python -m scripts.run_dev_experiments
```

Stage 1 uses 5 answer-free cases and BM25; the dev run compares bm25/e5/rrf
on 15 real no-history dev cases over all 79,141 candidates. Only each case's
`current_request` goes into retrieval. Gold file paths go solely to A's
unchanged scorer subprocess. Neither test-set performance nor formal history
or rewrite experiments are used for these measurements.

The dev script measures dataset load, tokenizer/model load, BM25 indexing and
cache validation/load separately. Query latency includes preparation, E5 query
encoding where applicable, full-pool scoring/ranking and result construction.
RRF includes both top100 searches and fusion. Calls are synchronous on CPU.
Two warmup passes precede five repeats: 75 timed samples per method, with
p50/p95, query length/truncation and environment recorded in `.cache/full-dev/`.
Offline skill encoding is recorded separately by the full-cache build helper.

The generic benchmark accepts a JSON array of final query strings via
`python -m scripts.benchmark --queries PATH ...`; see `--help` for its full
arguments. The recorded experiment uses A's answer-free cases directly instead.

## 7. Inspect or regenerate compact reports

The committed [full report](person-b-full-results.md) and
[JSON evidence](../reports/person_b/) document the actual recorded run.
Raw predictions, query audits and timing samples remain ignored under `.cache/`.
`scripts.summarize_results` reads existing validated local artifacts; it does
not rerun retrieval or scoring, and needs the full set of validation logs and
the standalone example response used in the original delivery. It is not the
next required command after an isolated custom benchmark.

After a new experiment, record its actual versions, inputs and output location
before replacing evidence. Do not edit old metric values manually or treat the
[historical small-fixture report](retrieval-validation.md) as full-data results.

## Follow-up controlled experiments (#6 / #7)

The original full report remains a historical baseline. The
[RRF regression report](issue6-rrf-comparison.md) freezes the same E5 top100
and original A scorer to isolate zero-score lexical padding. The
[Elasticsearch report](issue7-elasticsearch-comparison.md) reuses that exact
control file while replacing only the lexical engine with its documented
configuration. It includes index/start/stop commands, all four metrics and
per-case rank/term evidence. Elasticsearch is not a new production API method
and is not required to run the ordinary BM25/E5/RRF module.
