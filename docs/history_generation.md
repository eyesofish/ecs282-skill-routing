# Fixed History Generation Decisions

This document separates requirements already fixed by the project proposal from
implementation choices made by Person A. The machine-readable source of truth
is `data/config/history_generation_v1.json`.

## Fixed by the Proposal

- History types are Related and Unrelated, plus a No History baseline.
- Nonempty history target lengths are 500, 2,000, and 4,000 tokens.
- The 60 main test tasks produce seven conditions each, for 420 cases.
- Histories are generated once, saved, and reused across experiment methods.
- Person A owns history generation; Person C owns how a saved history is used
  for Fixed Window and Query Rewriting.

The proposal separately limits retrieval input to 256 E5 tokens. That limit is
not the definition of a 500/2,000/4,000-token history.

## Person A Implementation Decisions

These details were not fixed by the proposal and are therefore versioned here:

- Generation model and length tokenizer:
  `Qwen/Qwen2.5-3B-Instruct` at Hugging Face revision
  `aa8e72537993ba99e69dfaafa59ed015b17504d1`.
- Length tolerance: plus or minus 5%.
- Accepted inclusive ranges: 475-525, 1,900-2,100, and 3,800-4,200 tokens.
- Token count: sum the tokenizer length of each message's `content` with
  `add_special_tokens=False`. Do not count roles, JSON syntax, separators, or
  `current_request`.
- Generation is greedy (`do_sample=false`) with seed 282 recorded. The seed is
  retained for the complete run configuration even though greedy decoding does
  not sample.
- Each history contains exactly four alternating messages. The accepted total
  token range is divided across those messages with 2:3:2:3 weights. Qwen
  generates plain message text with matching `min_new_tokens` and
  `max_new_tokens`, avoiding fragile long-JSON generation.
- Each history gets up to four attempts if a message is empty or the tokenizer
  recount falls outside the accepted total range.
- A valid nonempty history alternates user/assistant, begins with user, ends
  with assistant, and stores only `role` and `content` per message.
- The active Related v2 and Unrelated v2 message prompts are stored under
  `prompts/history/v2/`. The original v1 whole-history JSON prompts remain only
  as an audit trail and must not be used for generation.
- An Unrelated history uses another task as a donor topic and must neither
  discuss nor anticipate the target task. Donor assignment will be fixed and
  saved before the full generation run.

Qwen was selected because it is already the project's primary query-rewriting
model, so history length is measured in the tokenization most relevant to the
component that consumes the full history. Person B still applies the separate
E5 tokenizer rule at the 256-token retrieval boundary.

## Reproducibility Metadata

Every generated case will record or be traceable to:

- task, split, condition, history type, target tokens, and actual tokens;
- model and tokenizer IDs and exact revisions;
- prompt version, generation settings, and seed;
- donor task for Unrelated history;
- generation status and validation status.
- per-history generation time and peak allocated GPU memory by device.

The generator will not run during retrieval experiments. Once accepted, the
same fixed JSONL artifacts are used by Query Only, Fixed Window, and Query
Rewriting experiments.

The batch generator is `scripts/data/generate_histories.py`. It writes an
append-only checkpoint after every completed case, skips successful records on
rerun, supports bounded Kaggle batches with `--task-offset` and `--task-limit`,
and materializes model-safe cases separately from generation metadata. After
all batches finish, `--materialize-only` builds the complete artifact without
loading Qwen again.
The Kaggle entry point is `notebooks/stage2_history_generation_kaggle.ipynb`;
operational details are in `docs/kaggle_history_runbook.md`.

## Local Setup and Length Check

The base test suite does not download a model. Install generation dependencies
only on the machine used to create or validate histories:

```powershell
python -m pip install -r requirements-history.txt
```

To check a JSON file containing one nonempty history array:

```powershell
python scripts/data/history_tokenization.py path/to/history.json --target 500
```

The command prints the target, accepted range, actual Qwen token count, and an
`accepted` boolean. It returns a nonzero exit code for malformed or out-of-range
history.

## Current Status

The model/tokenizer, revision, prompts, counting rule, tolerance, generation
parameters, base artifacts, batch generator, strict verifier, and Kaggle
Notebook are implemented. No formal history artifact has been generated or
marked complete yet; the dev pilot and formal run still require Kaggle GPU.
