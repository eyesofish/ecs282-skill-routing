# Unrelated History Message Prompt v2

Create one plain-text message in a synthetic conversation that occurred before
a separate current request. The conversation must stay on the unrelated donor
topic and must not anticipate the target request.

Donor request used only to define the unrelated topic:

<donor_request>
{{DONOR_REQUEST}}
</donor_request>

Target current request that must not be discussed:

<target_request>
{{CURRENT_REQUEST}}
</target_request>

Conversation so far:

<conversation_so_far>
{{CONVERSATION_SO_FAR}}
</conversation_so_far>

Write message {{MESSAGE_INDEX}} of 4. Its role is {{MESSAGE_ROLE}}. Its content
must be between {{MIN_MESSAGE_TOKENS}} and {{MAX_MESSAGE_TOKENS}} Qwen tokens.

Requirements:

- Return only the message content. Do not add a role label, JSON, Markdown
  fence, preface, token count, or commentary.
- Continue coherently from the conversation so far and stay on the donor topic.
- A user message should raise realistic questions, constraints, observations,
  or follow-up concerns. An assistant message should respond constructively.
- Do not copy the donor request verbatim and do not discuss, solve, foreshadow,
  or borrow constraints from the target request.
- Do not claim that files were read, code ran, or results were observed.
- Do not mention benchmarks, routing, retrieval, ground truth, labels, skill
  IDs, skill names, or which tool should be selected.
- Do not repeat forbidden answer-management terms even to say that they are
  irrelevant, unavailable, hidden, or should not be discussed.
- Finish the message naturally within the requested token interval.
