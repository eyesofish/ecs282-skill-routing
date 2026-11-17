# Installation, local cache, retrieval and measurement

See [the provisional contract](skill-retrieval.md) first. All examples run from
`/Users/serena/Documents/282`. They are commands for a future approved setup,
not a record of installations or downloads already performed. The actual
approved local setup and small-data results are recorded separately in
[the real-model validation report](retrieval-validation.md).

## Installation (requires permission before running)

Use Python 3.10+ for a new environment. Current dependency-free-of-download
tests also run under the existing Python 3.9 with its preinstalled NumPy.

```sh
cd /Users/serena/Documents/282
git check-ignore -v .venv/ .models/ .cache/
mkdir -p .cache/tmp .cache/pip .cache/pycache
export TMPDIR="$PWD/.cache/tmp"
export PIP_CACHE_DIR="$PWD/.cache/pip"
export PIP_CONFIG_FILE=/dev/null
export PYTHONPYCACHEPREFIX="$PWD/.cache/pycache"
export XDG_CACHE_HOME="$PWD/.cache/xdg"
export HF_HOME="$PWD/.cache/huggingface"
export TORCH_HOME="$PWD/.cache/torch"
python3 -m venv .venv
.venv/bin/python -m pip install --cache-dir .cache/pip -r requirements.txt
```

Dependencies are NumPy (matrix operations/memmap), PyTorch (model inference),
Transformers and SentencePiece (E5/tokenization). Packages go in `.venv/`, pip
downloads in `.cache/pip/`. Allow roughly 1–3 GB combined, varying by platform
and selected wheels; CUDA variants may be substantially larger. Requirements
are bounded ranges, not a verified lockfile. A real-model run must record the
resolved versions (the benchmark does this).

Before downloading, choose an immutable commit from the
[E5 model repository](https://huggingface.co/intfloat/multilingual-e5-base).
Record that exact 40-character SHA. Download only a Transformers PyTorch
snapshot, excluding ONNX/OpenVINO and duplicate weight formats. Expect about
1.1–1.3 GB for one float32 weight set plus tokenizer/config; this is an
estimate, not a measured download. Example, after approval and replacing SHA:

```sh
export HF_HOME="$PWD/.cache/huggingface"
export MODEL_REVISION=REPLACE_WITH_40_CHARACTER_COMMIT_SHA
.venv/bin/python -c 'import os; from huggingface_hub import snapshot_download; snapshot_download(repo_id="intfloat/multilingual-e5-base", revision=os.environ["MODEL_REVISION"], local_dir=".models/multilingual-e5-base", allow_patterns=["*.json", "*.model", "*.txt", "model.safetensors"])'
```

Verify the selected revision actually supplies `model.safetensors`; if only
`pytorch_model.bin` is available, select that weight file instead. Do not
download both. Runtime always uses `local_files_only=True`. Set `HF_HOME` as
above for all runtime commands to keep library cache state in the project.
Use a dedicated model folder; its file contents are hashed for cache identity.
The supplied revision is provenance, while local file hashes are the actual
identity check; the code does not remotely certify that a directory matches SHA.

Real skills must be supplied separately; their format/size is unknown. Do not
treat `tests/fixtures/skills.json` (four synthetic rows) as real skills.

## Build and retrieve

```sh
.venv/bin/python -m skill_retrieval.cli build-cache \
  --data data/skills.jsonl --model-dir .models/multilingual-e5-base \
  --revision "$MODEL_REVISION" --cache .cache/skills-e5 --batch-size 32 \
  --output .cache/cache-build-report.json

.venv/bin/python -m skill_retrieval.cli retrieve \
  --data data/skills.jsonl --model-dir .models/multilingual-e5-base \
  --revision "$MODEL_REVISION" --cache .cache/skills-e5 \
  --method rrf --query '查询明天的天气' --top-k 20
```

Use `--method bm25`, `e5`, or `rrf`. Even BM25 needs the local E5 tokenizer
for the shared 256-token policy, but it does not load model weights. BM25 does
not require `--revision` or a dense cache. `--field-map` accepts, for example,
`'{"skill_id":"id","name":"title","description":"text","metadata":"extra"}'`.
Mapping is top-level only. Build and retrieval must use the same mapping,
batch size, model files/revision, device, thread count and settings. CLI default
is six PyTorch threads (`--threads 6`). Changed identities fail
with a cache error; use `build-cache` or explicit `--rebuild-cache` to replace.
Never rebuild while another process is using that directory. Do not edit
model files or cache files during use.

At 79,141 rows the 768-dimensional matrix is ~232 MiB; an atomic rebuild
temporarily needs another matrix of the same size. Encoding is batched and
the matrix is memory mapped. Dataset JSON/metadata and BM25 postings remain
in RAM; total memory depends on document length. There is no claim of full
corpus performance or cache completeness until real data is run.

## Person A: rewriting handoff

Person A owns rewriting and any failure/fallback policy. Pass exactly one
final string. The B module neither imports nor invokes a rewriter.

```python
from skill_retrieval import BM25, Hybrid, QueryPolicy, load_records
from skill_retrieval.dense import Dense, E5Encoder, local_tokenizer
import torch

torch.set_num_threads(6)
records = load_records("data/skills.jsonl", {"skill_id": "id"})
tokenizer = local_tokenizer(".models/multilingual-e5-base")
policy = QueryPolicy(tokenizer)
encoder = E5Encoder(".models/multilingual-e5-base", revision=MODEL_REVISION,
                    tokenizer=tokenizer)
sparse = BM25(records, policy)
dense = Dense(records, policy, encoder, ".cache/skills-e5")
retriever = Hybrid(sparse, dense)

# final_text is supplied by A; rewriting/fallback happens outside this module.
hits = retriever.retrieve(final_text, top_k=20)
token_audit = dict(retriever.last_query_info)
```

Instances expose `last_query_info` for sequential use. For concurrent requests,
use separate retriever instances or serialize retrieval and audit collection;
this mutable field is not a per-request concurrent tracing API.

## Person C: evaluation handoff

Each hit has `{skill_id, rank, score, metadata}`. Join labels using the original
ID **and type**, not its string representation. Rank starts at 1; ties follow
input row order. Compare recall/MRR/nDCG across methods, not raw scores.
Label schema and ground-truth mapping are still awaiting the real dataset.

```python
outputs = {}
for method, index in {"bm25": sparse, "e5": dense, "hybrid": retriever}.items():
    outputs[method] = {
        "hits": index.retrieve(final_text),
        "query_info": dict(index.last_query_info),
    }
# Persist outputs with C's query identifier and label set outside the retriever.
```

## Latency benchmark

Supply a JSON array of final query strings. The three fixture queries may be
used only for a smoke run. Evaluate each method with the same real query set:

```sh
.venv/bin/python -m scripts.benchmark \
  --data data/skills.jsonl --queries data/final-queries.json \
  --model-dir .models/multilingual-e5-base --revision "$MODEL_REVISION" \
  --cache .cache/skills-e5 --method rrf --warmup 2 --repeats 5 \
  --output .cache/rrf-benchmark.json
```

Repeat with `--method bm25` and `--method e5`. The report separates dataset,
tokenizer and model load (including model hashing), BM25 indexing, and dense
cache validation/load time. Offline passage encoding plus cache writing is
recorded by `build-cache` or by benchmarking with `--rebuild-cache`; otherwise
it is `null`, never falsely zero. Compare build reports separately from warm
query latency. The warm benchmark records per-call latency and token audit,
p50/p95 (linear percentile), sample count, distinct input count, warmup calls,
software versions, OS/CPU, device, thread environment and model settings.

Every timed retrieval includes tokenization/truncation, E5 query encoding if
applicable, similarity/scoring, ranking and result construction. GPU/MPS output
is copied to CPU before return, so accelerator work is complete within timing.
Passage encoding and index/model loading are outside query samples. This is
sequential in-process latency, not service throughput or a cold-start measure;
repeated query sets and warm page caches can affect reported performance.

## Checks without model downloads

```sh
python3 -m unittest discover -s tests -v
python3 -m skill_retrieval.cli --help
python3 -m scripts.benchmark --help
git diff --check
```

These tests use existing NumPy and deliberately labeled tokenizer/encoder test
doubles (the opt-in integration tests skip without a local model). They verify algorithms, budgets against the tokenizer protocol,
cache invalidation, ID alignment, and benchmark accounting. They **do not**
validate E5 model loading, real tokenizer boundaries, model quality, or
compatibility/performance on 79,141 real skills. No full cache or model timing
result is fabricated. Local real-model integration and boundary checks have
since been run using the opt-in suite; see the validation report for exact
checks and commands. The current A/C contract, full-data procedure and actual
results are in [B_HANDOFF.md](B_HANDOFF.md) and the full results report.
