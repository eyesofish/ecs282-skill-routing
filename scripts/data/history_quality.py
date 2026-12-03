#!/usr/bin/env python3
"""Clean and quality-check synthetic history turns (history-generation v3).

Every rule here comes from a concrete failure in the 2026-11-14 Kaggle pilot
(see docs/reviews/v2_pilot_2026-11-14.md). The same functions run inside the
generator (to reject and rewrite a bad turn) and inside the final verifier
(to reject a bad history that somehow reached a checkpoint).
"""

from __future__ import annotations

import re
from functools import lru_cache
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

# --- v3.4 rules, from the manual review of the v3.3 dev run (2026-11-18) ---
# Prompt meta-talk: the model answered the rewrite instruction instead of
# writing the chat message ("Sure, here's a revised draft addressing ...").
META_TALK = re.compile(
    # "version" alone is common in real tasks ("the new version of Spring"),
    # so only "revised/rewritten/improved version" counts; "draft" is rarer.
    r"\b(?:revised|rewritten|improved) (?:draft|version)\b"
    r"|\b(?:new|updated|previous|earlier|first) draft\b"
    r"|\bhere(?:'|’)?s (?:a |an |the |my )?(?:revised |rewritten |updated |improved |new )?"
    r"(?:draft|version|message|reply|response)\b"
    r"|\b(?:draft|version) (?:addressing|that (?:fixes|addresses))\b",
    re.IGNORECASE,
)
# Fragments of the generation prompt copied into a message.
PROMPT_ECHO = re.compile(
    r"what this message should do|\blength: about\b|never more than \d+ words"
    r"|background notes|the speaker is\b|write the next message|\bturn goal\b",
    re.IGNORECASE,
)
# Numbered or bulleted list lines and bold text (messages must be prose).
MARKDOWN_LIST = re.compile(r"(?m)^\s*(?:[-*•]|\d+[.)])\s+\S|\*\*\S")
# A user turn that opens like an assistant acknowledging a request.
USER_ACKNOWLEDGEMENT = re.compile(
    r"^\W*(?:sure|certainly|absolutely|of course|okay|ok|alright|great|"
    r"happy to help|glad to help|no problem|understood)\b[,!.]?\s*",
    re.IGNORECASE,
)
# Phrases with which a "user" offers help instead of asking for it.
ASSISTANT_PHRASES = re.compile(
    r"\bhow (?:can|may) i (?:help|assist)\b|\bi(?:'d| would) (?:love|be happy|be glad) to help\b"
    r"|\b(?:happy|glad) to (?:help|assist)\b|\bfeel free to ask\b"
    r"|\blet me know (?:if|how|what) (?:you|i can)\b|\bi can help you\b"
    r"|\bwhat (?:aspect|part)s? (?:of [^?]*)?(?:might )?(?:you )?(?:find )?(?:confus|unclear)"
    r"|\bdo you have any (?:other |more )?questions\b",
    re.IGNORECASE,
)
# A user question that casts doubt on a fixed task fact. v3.3 contradictions
# started with such questions and continued with hallucinated answers. Only
# flagged when the phrase is not part of the task request itself.
USER_DOUBT = re.compile(
    r"\bskip(?:ping)?\b|\bignor(?:e|ing)\b|\binstead of\b|\brather than\b"
    r"|\bis (?:it|this|that) really\b|\bdo (?:we|i) (?:really|even|actually) need\b"
    r"|\bis (?:it|this|that) (?:even )?(?:necessary|required)\b",
    re.IGNORECASE,
)
_META_PREAMBLE = re.compile(
    r"^\W*(?:(?:sure|certainly|okay|ok|absolutely|of course)\W+)?"
    r"here(?:'|’)?s (?:a |an |the |my )?(?:revised |rewritten |updated |improved |new )?"
    r"(?:draft|version|message|reply|response)[^\n:]{0,80}:\s*",
    re.IGNORECASE,
)
_NORMALIZE_DROP = re.compile(r"[`\"'“”‘’]")
_SPACES = re.compile(r"\s+")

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
    # v3.4: "Sure, here's a revised draft ...:" before the real message.
    text = strip_meta_preamble(text)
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


def strip_meta_preamble(text: str) -> str:
    """Drop an opening such as "Sure, here's a revised draft addressing X:"."""
    return _META_PREAMBLE.sub("", text, count=1).lstrip()


def strip_user_acknowledgement(text: str) -> str:
    """Drop "Sure," / "Certainly," at the start of a user turn.

    In v3.3, 13% of user turns opened like this. The rest of the turn is
    usually a fine question ("Sure, could you explain ...?"), so the word is
    removed instead of rejecting the whole turn. Turns that still sound like
    the assistant are rejected by turn_issues.
    """
    stripped = USER_ACKNOWLEDGEMENT.sub("", text, count=1)
    if stripped == text or not stripped:
        return text
    return stripped[0].upper() + stripped[1:]


def normalize_for_match(text: str) -> str:
    """Lowercase, drop quotes and backticks, collapse whitespace, drop a final period."""
    text = _NORMALIZE_DROP.sub("", text.lower())
    return _SPACES.sub(" ", text).strip().rstrip(".").strip()


# A required fact must not continue into a longer path or identifier:
# `/root/mass_report.json` is not found in `/root/mass_report.json.bak`, and
# `nthreads=4` is not found in `nthreads=40` (PR #20 review). A sentence
# period or a comma after the fact is fine.
_FACT_LEFT = r"(?<![\w/\\])(?<!\w[.\-])"
_FACT_RIGHT = r"(?![\w/\\])(?![.\-][\w/\\])"
# An absolute path must be a complete path literal (PR #20 review). It may only
# start after whitespace or opening punctuation, so `/tmp/work/../root/...`,
# `./root/...`, `~/root/...`, `$DIR/root/...`, `${WORK}/root/...`, and
# `C:/root/...` name other files than `/root/mass_report.json`. It may only be
# followed by whitespace or closing punctuation, so backups such as
# `/root/mass_report.json~` or `.bak` do not count. A word before a colon
# (`path:/root/...`) and `--output=/root/...` are fine.
_PATH_LEFT = r"(?:^|(?<=[\s(\[{=:,;<>|*]))(?<!(?<!\w)[a-z]:)"
_PATH_RIGHT = r"(?=$|[\s,;:!?)\]}*<>|]|\.(?![\w/\\~]))"


@lru_cache(maxsize=None)
def _fact_pattern(fact: str) -> re.Pattern[str]:
    normalized = normalize_for_match(fact)
    if normalized[:1] in ("/", "\\"):
        return re.compile(_PATH_LEFT + re.escape(normalized) + _PATH_RIGHT)
    return re.compile(_FACT_LEFT + re.escape(normalized) + _FACT_RIGHT)


def missing_required_facts(text: str, required_facts) -> list[str]:
    """Required facts (history-dependent requests) that do not appear in ``text``.

    The comparison ignores case, quotes, backticks, extra spaces, and a final
    period, so `/root/answer.json` and /root/answer.json both count. The fact
    must stand on its own: a longer path, file name, or number that only
    starts with it does not count.
    """
    haystack = normalize_for_match(text)
    return [fact for fact in required_facts if not _fact_pattern(fact).search(haystack)]


def without_required_facts(text: str, required_facts) -> str:
    """Remove required facts so the copy check does not punish quoting them."""
    result = normalize_for_match(text)
    for fact in required_facts:
        result = _fact_pattern(fact).sub(" ", result)
    return result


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
    required_facts: tuple[str, ...] = (),
    copy_exempt: tuple[str, ...] = (),
) -> list[str]:
    """Return human-readable reasons why one cleaned turn is unacceptable.

    ``source_request`` is the request whose facts the turn was written from
    (the target for Related, the donor for Unrelated). ``forbidden_terms`` is
    only used for Unrelated turns: target-only topic words. ``role`` enables
    the user-only rules (must ask a question; must not repeat an earlier
    question in different words; must not sound like the assistant or doubt a
    task fact). ``required_facts`` must all appear in the turn. Phrases in
    ``required_facts`` or ``copy_exempt`` are excluded from the copy check,
    because history-dependent requests copy them on purpose.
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
        if USER_ACKNOWLEDGEMENT.match(text) or ASSISTANT_PHRASES.search(text):
            issues.append(
                "the user sounded like the assistant; the user owns the project "
                "and asks for help, never offers it"
            )
        source_lower = source_request.lower()
        doubts = sorted(
            {
                match.group(0).lower()
                for match in USER_DOUBT.finditer(text)
                if match.group(0).lower() not in source_lower
            }
        )
        if doubts:
            issues.append(
                "the user questioned or tried to change a fixed project fact "
                f"({', '.join(doubts)}); ask how to carry it out instead"
            )
    if META_TALK.search(text) or PROMPT_ECHO.search(text):
        issues.append(
            "it talked about drafts, versions, or these instructions instead of "
            "being the chat message itself"
        )
    if MARKDOWN_LIST.search(text):
        issues.append("it used a list or bold text; write plain sentences")
    if required_facts:
        missing = missing_required_facts(text, required_facts)
        if missing:
            quoted = "; ".join(f'"{fact}"' for fact in missing)
            issues.append(f"it must contain these exact phrases: {quoted}")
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
    exempt = tuple(required_facts) + tuple(copy_exempt)
    copy_tokens = words(without_required_facts(text, exempt)) if exempt else tokens
    copied = set(ngrams(copy_tokens, COPY_NGRAM)) & set(ngrams(words(source_request), COPY_NGRAM))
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


# Problems that make a history unusable even under the quality fallback
# (2026-11-25): a missing required fact breaks the dependent diagnostic,
# answer-management words and foreign text or speaker labels break the case,
# and a cut-off message is not a chat message. Every other rule is a quality
# preference that the fallback may break, and such histories are flagged.
_HARD_ISSUE_MARKERS = (
    "must contain these exact phrases",
    "required fact missing",
    "non-English characters",
    "speaker label line",
    "answer-management terms",
    "ends mid-sentence",
)


def hard_issues(issues) -> list[str]:
    """The issues that the quality fallback never accepts."""
    return [issue for issue in issues if any(marker in issue for marker in _HARD_ISSUE_MARKERS)]


def history_issues(
    history: list[dict[str, str]],
    *,
    source_request: str,
    forbidden_terms: set[str] | None = None,
    required_facts: tuple[str, ...] = (),
) -> list[str]:
    """Run turn checks over a saved history; used by resume and the verifier.

    ``required_facts`` (history-dependent requests) must each appear in some
    user turn of the history; a single turn need not contain all of them.
    """
    issues: list[str] = []
    if required_facts:
        user_text = "\n".join(m["content"] for m in history if m.get("role") == "user")
        for fact in missing_required_facts(user_text, required_facts):
            issues.append(f"required fact missing from the user turns: {fact!r}")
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
            copy_exempt=required_facts,
        ):
            issues.append(f"message {index}: {issue}")
        if not _SENTENCE_END.search(content):
            issues.append(f"message {index}: it ends mid-sentence")
        earlier.append(content)
        if message.get("role") == "user":
            earlier_user.append(content)
    return issues
