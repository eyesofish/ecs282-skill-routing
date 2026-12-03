# Person B retrieval handoff

For directory ownership and reading order, start with [PROJECT_GUIDE.md](PROJECT_GUIDE.md).
Resource preparation commands are maintained in [retrieval-usage.md](retrieval-usage.md).

2026-11-24 followup: [historical scorer selection and C #16 revalidation](reviews/person-b-followup-2026-11-24.md).
The historical scorer now launches from its pinned snapshot, with absolute
input/output paths; Stage 1 is 5/5 and all saved dev per-case metrics are
unchanged. C's `cc8bfa0` diagnostic fix passes 170 tests and two real damaged
cache checks. [English report and slide contribution for #24](report/person-b-diagnostic-section.md)
is ready for method/slide 7 integration; formal diagnostic results await #21.

## Versions and scope

Current integration review (2026-11-22, Pacific time): main / C PR #13 at
`a34eb9b0a56b35fcd9f67cfde58b043277f56632`; C PR #14 at
`5b5b6541e611001403f4fcaeccd522c47c6f7a15`; C's frozen B dependency at
`e37ffff7a6b27c256b023fd8f1659e0f7fb5248e`. Main's existing A/C files are
retained in this branch. PR #14 was reviewed in an isolated checkout and is
not included here. See [the first independent review](reviews/person-b-pr13-pr14-review.md).
The follow-up [dense/cohort review](reviews/person-b-pr16-pr19-review.md) now
also verifies PR #16 `a5523d0` and PR #19 `8b9e883`: each has nine real Go runs,
945 dev predictions and 18,900 positions identical to direct B calls. Those
C feature branches remain separate. The only C-code correction in this B
integration PR preserves startup failure diagnostics, with a regression test.

The original B baseline and #6/#7 controlled experiments deliberately retain
their historical pins: A `5b8d18727e4a0f7bd909c9c8f086f26305a8467b` and
C mock `704d04ed0f77dc4b41d58877b69ea8faff47706c`. Their ignored
`.cache/teammates/` exports are experimental snapshots, not current team status.
Neither the shared contracts nor the original measured results were rewritten.
No AGENTS.md applies in this checkout; the constitution is still a template.

Dataset: `pipizhao/SkillRouter-Eval-Core`, revision
`20a03920e7f08d76b67af367350d25ef4468198e`. A's 79,141-row candidate file
is 657,142,278 bytes with SHA-256
`c687c3af83bd44c6923c7deb3cee9c0d6534181cd5fee39b4059364bee655357`.
Model: `intfloat/multilingual-e5-base`, revision
`d128750597153bb5987e10b1c3493a34e5a4502a`.
All experimental settings are in `experiments/person_b_v2.json`.

## Python entry for C

Install dependencies in project `.venv` as described in `retrieval-usage.md`.
Run with `.venv/bin/python -B -m scripts.project_python ...` for local offline
cache/temp settings. Initialize once per Python process:

```python
from skill_retrieval.api import SkillSearch

search = SkillSearch.from_paths(
    candidates=".cache/dataset/candidates.jsonl",
    model_dir=".models/multilingual-e5-base",
    revision="d128750597153bb5987e10b1c3493a34e5a4502a",
    cache_dir=".cache/full-e5", batch_size=32, num_threads=6,
)
result = search.search("Calculate mass from a mesh and material density",
                       method="bm25", top_k=20)
ranked_ids = result["ranked_skill_ids"]
# The same initialized object supports method="e5" and method="rrf".
```

Omit `cache_dir` to initialize BM25 only, without loading E5 weights. It still
uses the E5 tokenizer. `SkillSearch.search` takes final text and returns
ordered original IDs, effective text, token counts, truncation flag, pool
size and local retrieval latency. The low-level per-method
`retrieve(query, top_k=20)` returns `{skill_id, rank, score, metadata}` hits.
BM25/cosine/RRF scores are method-specific and cannot be compared directly.

For C's proposed request envelope, an in-process helper is available:

```python
response = search.request({"request_id": "demo-001", "query": "查询天气",
                           "method": "rrf", "top_k": 20})
# success shape (values depend on data/query):
# {request_id, status: "ok", ranked_skill_ids, effective_query,
#  query_tokens_before, query_tokens_after, truncated, pool_size,
#  retrieval_latency_ms}
# errors: {request_id, status: "error", error: {code, message}}
```

The helper is a Python callable. C owns the persistent subprocess, JSONL I/O,
lifecycle/timeout and Go error handling. **Real Go → Python BM25 invocation is
now independently verified**: PR #13 Query Only matched all 300 positions on
15 dev cases; PR #14 Query Only and Fixed Window each passed 105/105 cases.
Replaying C's saved rewrites through B reproduced all 2,100 positions. This
review made no paid API calls. The follow-up review additionally verifies
real Go E5/RRF and frozen rewrites on all 105 provisional dev cases for both
PR #16 and #19. A pre-existing startup-error traceback race was reproduced,
fixed in this integration branch and validated with real rejected caches.
Initialization failures raise clearly; they do not silently build a new
cache or downgrade retrieval methods. Unsupported/uninitialized methods,
blank queries, invalid top_k and empty pools give explicit request errors;
unexpected backend exceptions give `retrieval_failed`.

## Query and document rules

Every method shares the same E5 tokenizer and prepared query. Prefix
`query: ` and special tokens count inside 256 tokens; truncate right. E5
uses the retained IDs directly, while BM25 uses their decoded text without
the marker. The response reports that decoded effective text, counts before
and after (including prefix/specials) and a flag. `search.prepare_query(text)`
also exposes the exact input IDs for C's window-budget work; decoded text is
an audit view and need not re-tokenize to identical IDs. B never rewrites or
falls back between original and rewritten queries, and never sees full cases
through this API. Objects are sequential; serialize calls or use separate
instances to avoid mutable `last_query_info` races.

Adapter accepts mapped `skill_id/name/description/body/metadata`; original
string/integer IDs and their types are preserved, duplicates rejected.
A's actual library uses strings. `body` is retained and hashed for cache
identity but **not indexed**. Index text is exactly `name + "\n" + description`.
BM25 uses the entire name/description and Unicode case-folded words plus
individual CJK ideographs. E5 adds `passage: `, right-truncating to 512 tokens
including its prefix and special tokens, attention-masked mean pooling and
L2 normalization. Batch encoding groups similar character lengths for CPU
efficiency but scatters every vector back to the original candidate row.

BM25 k1=1.5/b=0.75 with positive log IDF, no query term-frequency weight.
If fewer than top_k documents match lexically, zero-score candidates fill by
original row order; neither IDs nor `gt/` prefixes affect scoring. Ties in
all methods use original row order. RRF takes 100 from each method and sums
`1/(60+rank)`, one-based ranks, default top20. Only positive BM25 matches
contribute; standalone BM25's zero-score padding is excluded from fusion.
E5 zero/negative cosine values remain eligible by rank. The
[issue #6 report](issue6-rrf-comparison.md) records regression and dev evidence.
Its union is at most 200 even
when larger top_k is requested. Low-level top_k=0 returns [], negatives and
nonintegers fail; the C-facing API requires a positive integer. Low-level
blank queries return []; the C-facing helper reports an error.

## Full build and reuse

```sh
.venv/bin/python -B -m scripts.project_python -m scripts.snapshot_teammates
# Network step: A's pinned script, not a B reconstruction of its data logic:
.venv/bin/python -B -m scripts.project_python \
  .cache/teammates/a/scripts/data/prepare_eval_core.py \
  --raw-dir .cache/dataset/raw --output .cache/dataset/candidates.jsonl \
  --metadata .cache/dataset/built-manifest.json
.venv/bin/python -B -m scripts.project_python \
  .cache/teammates/a/scripts/data/verify_candidate_library.py \
  --candidates .cache/dataset/candidates.jsonl --raw-dir .cache/dataset/raw \
  --metadata .cache/teammates/a/data/manifests/eval_core_hard.json
.venv/bin/python -B -m scripts.project_python -m scripts.build_full_cache
```

The wrapper sets Hugging Face offline flags; A's explicit urllib data download
uses its immutable URLs. The first command requires the two pinned Git objects
(fetch origin if absent). Subsequent full-cache runs validate and reuse without
passage encoding except the documented five-row alignment QA. Ordinary Dense
initialization never encodes passages, as verified in a fresh process.

Cache schema 2 identifies full normalized content/order (including body and
typed IDs), ID-order hash, model/revision and actual local file hashes, text
construction, budgets, batching/normalization/pooling, dtype, versions, device
and thread settings. Matrix size/hash are checked before memmap loading.
Stale, corrupt and incomplete caches fail closed; an explicit rebuild is
required. Concurrent rebuilding/reading is unsupported. The full float32
matrix alone is 243,121,152 bytes; datasets/model/cache are never committed.

## Python experiments and A scoring

```sh
export SKILL_E5_MODEL_DIR="$PWD/.models/multilingual-e5-base"
export SKILL_E5_REVISION=d128750597153bb5987e10b1c3493a34e5a4502a
.venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v
.venv/bin/python -B -m scripts.project_python -m scripts.run_stage1
.venv/bin/python -B -m scripts.project_python -m scripts.run_dev_experiments
```

Stage1 uses A's five answer-free cases + real BM25 across the entire library.
Dev comparison uses A's 15 dev no-history cases with bm25/e5/rrf. Retrieval
receives **only current_request**. Case/task identifiers are bookkeeping only.
Gold file paths are given solely to A's unchanged evaluator subprocess, never
loaded by retrieval, query preparation, encoding or indexing code. Metrics
come from A's `src/evaluation`, not a B reimplementation. Test cases/labels are
not used in development or tuning. Raw predictions/audits/full timing samples
are ignored under `.cache/stage1-bm25` and `.cache/full-dev`.

## Contract differences and remaining external work

The current main C runner converts real BM25 predictions to A's strict v1
shape: schema version `"1.0"`, `success` / `error`, exactly 20 original IDs
on success, and `[]` plus a string error on failure. B's own request envelope
still uses `ok` and an error object; it is not an evaluator prediction.

The following table is **historical**, for C's original mock at `704d04e`:

| Field | A v1 prediction | Historical C mock |
|---|---|---|
| schema_version | string `"1.0"` | integer `1` |
| success status | `success` | `ok` |
| failure error | string | `{code, message}` |
| failure ranking | `[]` required | omitted |
| extra fields | forbidden | task_id/condition_id/simulated |
| method | bm25/e5/rrf | mock |

B's historical scripts still use their original pinned A evaluator to keep
the controlled studies comparable. The new C review uses the current strict
evaluator at `e377ece` and validates coverage and rankings independently.

Remaining external work: A's issue #11 must freeze the formal history
configuration/data. C's 105 v3.3 cases and saved rewrites are development
artifacts, not final experiment evidence. C owns the stacked #14 / #16 / #19
branches and their merge process. All currently available retrieval paths
have been independently validated; C can synchronize the small diagnostic
fix included here. A/C still need diagnostic-condition support in paired
analysis. B has
not generated formal histories, fabricated rewrites or called paid APIs.

Actual full-data results and passed checks are recorded in
[person-b-full-results.md](person-b-full-results.md) and
[reports/person_b/](../reports/person_b/).

## Completed validation and local commits

32 tests passed without skips at the original delivery; #6/#7 raised this to
38, and PR #10 raised B's current total to **47 passing tests, no skips**
(40 model-free plus 7 actual E5). After synchronizing main, the combined
Python 3.11 suite initially passed 182 tests and skipped only the 7 E5 tests; those 7
passed separately in the existing Python 3.9 model environment. PR #13's
142 and PR #14's 159 Python tests, both Go suites and `go vet` also passed.
The follow-up passed PR #16's 169 and PR #19's 178 Python tests and both Go
suites. After the diagnostic regression, the final integrated suite has
183 passes plus those 7 environment-gated E5 skips (190 discovered); Go
tests and vet pass. The original B model suite remains 47/47 at the same
retrieval package source version.
See the review for the exact split environments and reproduction commands.
The complete 79,141 x 768 matrix passed finite/normalization checks and
five-row re-encoding alignment QA; fresh-process load and build-command reuse
were verified with passage encoding disabled. Stage1 BM25 completed 5/5 cases;
dev bm25/e5/rrf each completed 15/15 using A's scorer. The standalone Python
RRF example returned 20 unique IDs from the full pool. Full latency/metrics,
environment and all measured phase timings are in the full results report.

Local implementation history:

- `233045d`: initial BM25/E5/RRF implementation, 26 tests including real E5;
  only small-fixture measurements at that stage.
- `267d818`: full-data adapter/cache/ID alignment and reuse, C-facing Python
  function and A's dev prediction/scoring integration; 25 unit tests and
  full-pool Stage1 BM25 validated before committing.
- `083e5c8`: the full-data report delivery; completed full matrix,
  32 passing tests, fresh-process reuse, full-pool dev latency/metrics and a
  final API error-classification correction. Subsequent documentation-only
  changes do not replace this measured implementation record.

No model, dependency, raw candidate/case/gold file, vector matrix, key or
temporary prediction is committed. `.specify/` and `.agents/` were left intact.

## Follow-up issue results

[Issue #6](issue6-rrf-comparison.md) is fixed: only positive BM25 matches get
lexical RRF credit. Standalone BM25, query preparation, the E5 cache and C's
Python call shape stay unchanged. The controlled 15-dev comparison reproduces
all baseline metrics and has no changed ranking because all lexical top100
entries are positive on those cases. Implementation commit: `32b1769`.

[Issue #7](issue7-elasticsearch-comparison.md) is an isolated Elasticsearch
8.17.10 experiment with name/description weights 1:1, standard analyzer,
k1=1.5/b=0.75 and the same frozen E5 list. Every configuration completed 15/15;
this ES configuration performs worse overall, with a few per-case gains.
It does not replace the production `bm25` implementation or add a formal
Go/Python adapter. Selected request quotations and matching evidence belong
to the analysis report; the full raw dataset and rankings remain ignored.
