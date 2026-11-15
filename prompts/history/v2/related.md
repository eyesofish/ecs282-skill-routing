# Related History Message Prompt v2

Create one plain-text message in a synthetic conversation that occurred before
the current request. The conversation must discuss the same underlying task and
goal as the current request without copying the final request.

Current request (context only; do not repeat it verbatim):

<current_request>
{{CURRENT_REQUEST}}
</current_request>

Conversation so far:

<conversation_so_far>
{{CONVERSATION_SO_FAR}}
</conversation_so_far>

Write message {{MESSAGE_INDEX}} of 4. Its role is {{MESSAGE_ROLE}}. Its content
must be between {{MIN_MESSAGE_TOKENS}} and {{MAX_MESSAGE_TOKENS}} Qwen tokens.

Requirements:

- Return only the message content. Do not add a role label, JSON, Markdown
  fence, preface, token count, or commentary.
- Continue coherently from the conversation so far.
- A user message should raise realistic questions, constraints, observations,
  or follow-up concerns. An assistant message should respond constructively.
- Discuss the same task's motivation, terminology, constraints, planning, or
  hypothetical approaches, but do not claim that files were read, code ran, or
  results were observed.
- Do not mention benchmarks, routing, retrieval, ground truth, labels, skill
  IDs, skill names, or which tool should be selected.
- Do not repeat forbidden answer-management terms even to say that they are
  irrelevant, unavailable, hidden, or should not be discussed.
- Do not reproduce the supplied current request.
- Finish the message naturally within the requested token interval.
