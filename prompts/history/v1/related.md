# Related History Prompt v1

You are creating a synthetic conversation history for a retrieval benchmark.
The history occurs before the current request and must be topically related to
that request.

Current request:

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
- Create a coherent earlier discussion in the same broad problem domain.
- The history may establish motivation, terminology, constraints, failed
  approaches, or related planning, but it must not repeat the current request
  verbatim.
- Do not mention this benchmark, routing, retrieval, ground truth, labels,
  skill IDs, skill names, or which tool should be selected.
- Do not claim that files were actually read, code was executed, or results
  were observed.
- Do not put the current request itself into the history.

The output must be valid JSON and suitable for direct storage as the `history`
array of an experiment case.
