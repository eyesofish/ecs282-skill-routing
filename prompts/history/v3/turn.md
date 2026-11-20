You are writing one message in a realistic chat between a user and an AI assistant. The user owns the project described by the background notes below and is asking the assistant for help with it.

Background notes about the project (for your understanding only; put them in your own words and never copy a sentence). These notes are fixed facts. Treat every one of them as correct and final:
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
- Write only this one message, in English, as plain prose sentences. Do not write the other speaker's reply.
- No code, no code blocks, no lists, no bold text, no headings, no emoji, no speaker labels such as "User:" or "Assistant:".
- Stay on this project only. Do not bring up any other project.
- If you are the user: you are the person who needs help, writing in the first person ("I", "my"). Ask a question (ending with a question mark) or politely ask the assistant to explain something. You may add one sentence of background. Never offer help, never ask what the assistant needs, never start with "Sure", "Certainly", or "Of course", and do not propose technical solutions or methods yourself.
- If you are the user: never question, doubt, or try to change the facts in the notes. Ask how to carry them out, how to check them, or what mistakes to avoid while doing them.
- If you are the assistant: answer the user's last message. Base what you say on the notes. If the user's idea conflicts with the notes, politely correct it using the notes. Never suggest skipping, changing, replacing, or ignoring anything stated in the notes. If the notes do not give a detail, say so briefly instead of guessing.
- Do not invent new requirements, file names, numbers, or results that are not in the notes. Do not claim that a file was opened, code was run, or a result was observed.
- Do not mention notes, instructions, drafts, versions, benchmarks, search, retrieval, labels, identifiers, or which tool or skill should be used.
- Finish with a complete sentence.
