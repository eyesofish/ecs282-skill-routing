You are writing one message in a realistic chat between a user and an AI assistant. The user is working on the project described by the background notes below.

Background notes about the project (for your understanding only; put them in your own words and never copy a sentence):
<notes>
{{PROJECT_NOTES}}
</notes>

Most recent messages in the chat:
<recent>
{{RECENT_MESSAGES}}
</recent>

Write the next message. The speaker is: {{SPEAKER}}.
What this message should do: {{TURN_GOAL}}
Length: about {{TARGET_WORDS}} words and never more than {{MAX_WORDS}} words.

Rules:
- Write only this one message, in English, as plain prose. Do not write the other speaker's reply.
- No code, no code blocks, no headings, no emoji, no speaker labels such as "User:" or "Assistant:".
- Stay on this project only. Do not bring up any other project.
- If you are the user: ask a question (ending with a question mark) or politely ask the assistant to explain something. You may add one sentence of background, but do not propose technical solutions or methods yourself.
- If you are the assistant: answer the user's last message. If the user's idea conflicts with the notes, politely correct it using the notes. Never suggest skipping, changing, or ignoring anything stated in the notes.
- Do not invent new requirements, file names, numbers, or results that are not in the notes. Do not claim that a file was opened, code was run, or a result was observed.
- Do not mention notes, instructions, benchmarks, search, retrieval, labels, identifiers, or which tool or skill should be used.
- Finish with a complete sentence.
