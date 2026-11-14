# Unrelated History Prompt v1

You are creating a synthetic conversation history for a retrieval benchmark.
The history occurs before a separate current request. It must be coherent but
unrelated to that current request.

Unrelated donor request used only to choose the history topic:

```text
{{DONOR_REQUEST}}
```

Target current request, which must not be discussed or anticipated:

```text
{{CURRENT_REQUEST}}
```

Target history length: approximately {{TARGET_TOKENS}} tokens under the
Qwen2.5-3B-Instruct tokenizer. A separate validator will enforce the accepted
range.

Requirements:

- Return only a JSON array of messages; do not add Markdown fences or commentary.
- Every item must contain exactly `role` and `content`.
- Alternate `user` and `assistant`, beginning with `user` and ending with
  `assistant`.
- Build a natural discussion based on the donor topic, without copying the
  donor request verbatim.
- Do not discuss, solve, foreshadow, or borrow constraints from the target
  current request.
- Do not mention this benchmark, routing, retrieval, ground truth, labels,
  skill IDs, skill names, or which tool should be selected.
- Do not claim that files were actually read, code was executed, or results
  were observed.
- Do not put either supplied request itself into the history.

The output must be valid JSON and suitable for direct storage as the `history`
array of an experiment case.
