#!/usr/bin/env python3
"""Clean and quality-check synthetic history turns (history-generation v3).

Every rule here comes from a concrete failure in the 2026-11-14 Kaggle pilot
(see docs/reviews/v2_pilot_2026-11-14.md). The same functions run inside the
generator (to reject and rewrite a bad turn) and inside the final verifier
(to reject a bad history that somehow reached a checkpoint).
"""

from __future__ import annotations

import re
from collections import Counter

from scripts.data.history_tokenization import LEAKAGE_PATTERNS


NGRAM = 8
# Copying from the task text is flagged at 10 consecutive words. At 8, common
# technical phrases ("identify the largest connected component by filtering
# out") were rejected in the v3.2 run, while v2's real problem was copying
# whole sentences.
COPY_NGRAM = 10
# A polite request ("Could you explain ...", "Please walk me through ...") is a
# valid user turn even without a question mark: the user is asking, not
# proposing a solution.
_REQUEST_PHRASE = re.compile(
    r"\b(?:could|can|would|will) you\b|\bplease\b|\bi(?:'d| would) like (?:you|to know|to understand)\b"
    r"|\bi(?:'m| am) (?:wondering|curious|not sure|unsure)\b|\bi wonder\b"
    r"|\b(?:help|walk) me\b|\bexplain\b|\bclarify\b|\btell me\b",
    re.IGNORECASE,
)
MAX_REPEATED_NGRAM_SHARE = 0.2
UNRELATED_TARGET_TERM_LIMIT = 4
# Share of content words two user turns may have in common (Jaccard). This is
# only a near-duplicate backstop: paraphrased repeats in the v3.1 smoke test
# scored 0.20-0.36, which overlaps with legitimate questions about the same
# fact. The real fix for repetition is the shuffled goal x fact schedule.
USER_REPEAT_JACCARD = 0.5

# Remnants of chat-template special tokens or tool-call markup.
_SPECIAL_MARKUP = re.compile(r"<\|[^|]*\|>|</?tool_call>|<\|im_(?:start|end)\|>")
# A line that only names a speaker, e.g. "user", "Assistant:", "xcai".
_ROLE_LINE = re.compile(
    r"^\s*(?:user|assistant|system|human|ai|bot)\s*[:：]?\s*$|^\s*[a-z]{2,10}\s*$",
    re.IGNORECASE,
)
_INLINE_ROLE = re.compile(r"^\s*(?:user|assistant|system|human)\s*[:：]\s*", re.IGNORECASE)
# Letters outside Basic/Extended Latin and Greek (CJK, Cyrillic, Arabic, ...).
_FOREIGN_LETTER = re.compile(r"[^\x00-ɏͰ-Ͽ\W\d_]")
_EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF☀-➿⬀-⯿️]"
)
_HEADING = re.compile(r"(?m)^\s*#{1,6}\s")
_META_TERMS = re.compile(
    r"\b(?:donor|target request|current request|final request|conversation flow|"
    r"synthetic|benchmark|retriev(?:al|e|ing)|routing|ground[ -]?truth|"
    r"skill[ _-]?ids?|(?:the|these|my|your|project) notes|as an ai|"
    r"here(?:'|’)?s (?:the|a|my) (?:message|continuation|next message|reply|response)|"
    r"message \d+(?: of \d+)?)\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?][\"')\]]*\s*$")
_WORD = re.compile(r"[a-z0-9]+")

STOPWORDS = frozenset(
    """
    about above after again against also although always among another anything
    around because been before being below between both cannot could does doing
    down during each either else enough every first from further have having here
    into itself just like make many more most much must need needs only other
    over same should since some such than that their them then there these they
    this those through under until upon very want were what when where which while
    will with within without would your yours you're we're it's i'm don't
    """.split()
)
# Words that are common across almost every task request and say nothing about
# a specific topic. They are ignored by the Unrelated target-overlap check.
GENERIC_TASK_WORDS = frozenset(
    """
    file files input output outputs result results data dataset value values
    format following example examples save write read create implement function
    functions script scripts python code test tests check using used please task
    tasks given provide provided return returns number numbers list name names
    should line lines column columns json root path directory folder report
    correct correctly within accuracy based each into make sure step steps final
    system systems error errors include includes including consider initial find
    identify extract calculate compute logic metrics performance process handle
    analysis analyze approach method model models time table structure details
    information simple run running work working plan help need found
    """.split()
)


def words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def ngrams(tokens: list[str], size: int = NGRAM) -> list[tuple[str, ...]]:
    return [tuple(tokens[index : index + size]) for index in range(len(tokens) - size + 1)]


def content_words(text: str) -> set[str]:
    return {
        token
        for token in words(text)
        if len(token) >= 4 and token.isalpha() and token not in STOPWORDS
    }


def clean_turn(text: str) -> str:
    """Keep only the first real message and drop trailing junk or fake turns.

    The pilot showed that junk always starts at a line boundary: a special-token
    remnant, a bare speaker line, or a line in a foreign script. Everything from
    the first such line onward is discarded. The kept text is then trimmed back
    to its last complete sentence.
    """
    text = _SPECIAL_MARKUP.split(text, maxsplit=1)[0]
    text = _INLINE_ROLE.sub("", text.strip(), count=1)
    kept: list[str] = []
    for line in text.splitlines():
        if kept and (_ROLE_LINE.match(line) or _FOREIGN_LETTER.search(line)):
            break
        if _INLINE_ROLE.match(line) and kept:
            break
        kept.append(line)
    text = "\n".join(kept).strip().strip('"').strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return trim_to_last_sentence(text)


def trim_to_last_sentence(text: str) -> str:
    """Drop an unfinished trailing sentence; return '' if none is complete."""
    if _SENTENCE_END.search(text):
        return text
    matches = list(re.finditer(r"[.!?][\"')\]]*(?=\s)", text))
    if not matches:
        return ""
    return text[: matches[-1].end()].rstrip()


def split_sentences(text: str) -> list[str]:
    return [part for part in re.split(r"(?<=[.!?])\s+", text.strip()) if part]


def target_only_terms(target_request: str, donor_request: str) -> set[str]:
    """Topic words of the target that never appear in the donor request."""
    return (
        content_words(target_request)
        - content_words(donor_request)
        - GENERIC_TASK_WORDS
    )


def turn_issues(
    text: str,
    *,
    source_request: str,
    earlier_turns: list[str],
    forbidden_terms: set[str] | None = None,
    role: str | None = None,
    earlier_user_turns: list[str] | None = None,
) -> list[str]:
    """Return human-readable reasons why one cleaned turn is unacceptable.

    ``source_request`` is the request whose facts the turn was written from
    (the target for Related, the donor for Unrelated). ``forbidden_terms`` is
    only used for Unrelated turns: target-only topic words. ``role`` enables
    the user-only rules (must ask a question; must not repeat an earlier
    question in different words).
    """
    issues: list[str] = []
    if not text.strip():
        return ["the message was empty or had no complete sentence"]
    if role == "user":
        if "?" not in text and not _REQUEST_PHRASE.search(text):
            issues.append("a user message must ask a question or make a request")
        own_words = content_words(text)
        if len(own_words) >= 4:
            for earlier in earlier_user_turns or []:
                other = content_words(earlier)
                union = own_words | other
                if union and len(own_words & other) / len(union) > USER_REPEAT_JACCARD:
                    issues.append("it repeats an earlier user question in different words")
                    break
    if _FOREIGN_LETTER.search(text):
        issues.append("it contained non-English characters")
    if _EMOJI.search(text):
        issues.append("it contained emoji")
    if "```" in text:
        issues.append("it contained a code block; write prose only")
    if _HEADING.search(text):
        issues.append("it contained a Markdown heading")
    if any(_ROLE_LINE.match(line) for line in text.splitlines() if line.strip()):
        issues.append("it contained a speaker label line")
    meta = sorted({match.group(0).lower() for match in _META_TERMS.finditer(text)})
    if meta:
        issues.append(f"it used forbidden meta words: {', '.join(meta)}")
    leaks = [pattern.pattern for pattern in LEAKAGE_PATTERNS if pattern.search(text)]
    if leaks:
        issues.append("it mentioned answer-management terms")

    tokens = words(text)
    own = ngrams(tokens)
    copied = set(ngrams(tokens, COPY_NGRAM)) & set(ngrams(words(source_request), COPY_NGRAM))
    if copied:
        example = " ".join(sorted(copied)[0])
        issues.append(f"it copied wording from the task text (e.g. '{example}')")
    counts = Counter(own)
    if any(value >= 3 for value in counts.values()):
        issues.append("it repeated the same phrase several times")
    if own:
        previous = set()
        for turn in earlier_turns:
            previous.update(ngrams(words(turn)))
        share = sum(1 for gram in own if gram in previous) / len(own)
        if share > MAX_REPEATED_NGRAM_SHARE:
            issues.append("it repeated text from earlier messages")
    if forbidden_terms:
        hits = sorted(set(tokens) & forbidden_terms)
        if len(hits) >= UNRELATED_TARGET_TERM_LIMIT:
            issues.append("it drifted toward a different project topic")
    return issues


def history_issues(
    history: list[dict[str, str]],
    *,
    source_request: str,
    forbidden_terms: set[str] | None = None,
) -> list[str]:
    """Run turn checks over a saved history; used by resume and the verifier."""
    issues: list[str] = []
    earlier: list[str] = []
    earlier_user: list[str] = []
    for index, message in enumerate(history):
        content = message["content"]
        for issue in turn_issues(
            content,
            source_request=source_request,
            earlier_turns=earlier,
            forbidden_terms=forbidden_terms,
            role=message.get("role"),
            earlier_user_turns=earlier_user,
        ):
            issues.append(f"message {index}: {issue}")
        if not _SENTENCE_END.search(content):
            issues.append(f"message {index}: it ends mid-sentence")
        earlier.append(content)
        if message.get("role") == "user":
            earlier_user.append(content)
    return issues
