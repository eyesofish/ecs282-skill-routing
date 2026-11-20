# Skill retrieval contract

This contract is for Person B's retrieval component and Person A/C integration.
A's pinned dataset has been reconstructed and verified (79,141 unique records,
exact SHA-256). Current A/C versions and actual full-corpus results are in
[B_HANDOFF.md](B_HANDOFF.md) and [person-b-full-results.md](person-b-full-results.md).

## Records and boundaries

The adapter produces `skill_id`, `name`, `description`, `body`, `metadata`. A mapping
maps canonical field names to top-level source field names. IDs remain their
original string or integer values (booleans and duplicates are rejected);
integer `1` and string `"1"` are distinct. Missing metadata becomes `{}`.
Names/descriptions must be strings; missing either is an error. Missing body
defaults to an empty string for older fixtures; A supplies it explicitly. Metadata must
be a JSON object. Input supports JSON arrays and JSONL objects.

`retrieve(query, top_k=20)` takes final retrieval text, never calls rewriting,
and never falls back to an original query. It returns a list of objects with
`skill_id`, one-based `rank`, `score`, and `metadata`. `top_k` is a nonnegative
integer; zero and blank queries return an empty list. Fewer than `top_k`
available candidates returns all available candidates. Invalid types fail
explicitly. All score ties use original corpus row order, not ID comparison.
BM25, cosine and RRF scores **cannot be compared directly across methods**.

## Token budget

Every method first applies the same multilingual E5 tokenizer policy. The
256-token query budget includes `query: ` and special tokens. Tokenize the
entire prefixed text without special tokens; keep its first
`256 - tokenizer.num_special_tokens_to_add(pair=False)` tokens, then build
special tokens. This is right truncation, not character/word truncation.
`last_query_info` records total token counts before/after truncation (including
prefix and specials), budget, and a truncation flag. E5 directly encodes these
IDs without a decode/re-tokenize round trip. BM25 uses the decoded, truncated
query text with the leading query marker removed. Empty queries are still
recorded but return no matches.

Skill text is `name + "\n" + description`; it uses `passage: ` and a separate
512-token limit including prefix and special tokens, right truncated. The
query's 256-token policy does not shorten skill documents for BM25. BM25 uses
case-folded Unicode word terms and individual CJK ideographs; punctuation is
ignored. BM25 uses k1=1.5, b=0.75 and positive log IDF; zero-score documents
fill any remaining requested ranks in original row order. Body is preserved
for identity validation but never indexed. IDs never contribute rank features.

## E5 and fusion

Model: `intfloat/multilingual-e5-base`. Masked mean pooling, L2-normalized
float32 embeddings, batch encoding, cosine similarity. Query encoding is
included in retrieval latency. Production uses local model files only and an
explicit immutable Hugging Face commit revision; no implicit downloads.

Public methods are `bm25`, `e5`, `rrf`. Hybrid retrieves up to 100 from each method independently, then sums
`1 / (60 + rank)` for each occurrence; ranks start at 1. Missing candidates
contribute zero. BM25 zero-score padding does not contribute lexical rank
credit: only positive lexical matches participate. A query with no lexical
matches keeps the E5 ranking. E5 zero/negative cosine values still receive
rank credit. See [issue #6 comparison](issue6-rrf-comparison.md).
Output defaults to 20 and ties use corpus row order. The
candidate union is at most 200, even when a larger top_k is requested.

## Cache contract

Disk float32 matrices retain corpus row order. Cache identity includes the
entire normalized dataset content and order (including ID types/body/metadata),
model identifier, immutable revision, hashes of local model files, pooling,
normalization, dtype, text construction, passage/query budgets, encoding batch
size/order, package versions, device and thread settings. Manifest
also records shape and matrix SHA-256; bad, stale or incomplete caches fail
closed. Matching builds reuse without encoding; stale caches require an explicit
rebuild. Writes use temporary files and atomic replacements;
concurrent readers may receive an explicit mismatch while a rebuild completes.
Concurrent writers are unsupported. No pickle or executable cache data.

Encoding groups documents by character length to reduce padding, scatters
vectors back to original row positions, and loading uses a read-only NumPy memmap;
there is no 79,141-row hard limit. At 79,141 x 768 float32 the matrix alone is
243,121,152 bytes (~232 MiB). Actual full-corpus checks are recorded separately
in the full results report. Toy fixtures are never a complete-corpus cache.
