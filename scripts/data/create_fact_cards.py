#!/usr/bin/env python3
"""Build request-only fact cards used as the content source for v3 histories.

A fact card lists short, verbatim fragments of one task's original request.
The history generator shows these facts to the model instead of the raw
request. Facts are extracted deterministically and never use skill text, gold
labels, or any information that is absent from the request itself.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from scripts.data.create_stage1_cases import write_jsonl


SCHEMA_VERSION = "1.0"
MAX_FACTS = 12
MIN_FACT_WORDS = 4
MAX_FACT_WORDS = 45

_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_LIST_MARKER = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`\"'(])")
_WORD = re.compile(r"[a-z0-9]+")
# A short line that names a file or key, e.g. "pid_controller.py:".
_FILE_HEADER = re.compile(r"^[\w./-]*[._][\w./-]*:$")


class FactCardError(ValueError):
    """Raised when a request cannot produce a valid grounded fact card."""


def normalize_words(text: str) -> list[str]:
    """Lowercase alphanumeric words; markdown, punctuation, and spacing vanish."""
    return _WORD.findall(text.lower())


def _strip_markdown(text: str) -> str:
    # Keep "__" because it is part of identifiers such as __init__.
    text = text.replace("**", "").replace("`", "")
    return re.sub(r"\s+", " ", text).strip()


def _is_prose(fragment: str) -> bool:
    """Keep natural-language fragments; drop data rows, schemas, and symbols."""
    words = fragment.split()
    alphabetic = [word for word in words if re.search(r"[A-Za-z]{2,}", word)]
    if len(alphabetic) < MIN_FACT_WORDS:
        return False
    if fragment.count(",") >= len(words) * 0.5:
        return False
    symbols = sum(1 for char in fragment if not (char.isalnum() or char.isspace()))
    return symbols <= len(fragment) * 0.2


def _shorten(fragment: str) -> str:
    """Cap a fact at MAX_FACT_WORDS words, preferring a clause boundary."""
    words = fragment.split()
    if len(words) <= MAX_FACT_WORDS:
        return fragment
    head = " ".join(words[:MAX_FACT_WORDS])
    cut = max(head.rfind(", "), head.rfind("; "))
    if cut >= len(head) // 2:
        head = head[:cut]
    return head.rstrip(",;: ")


def extract_facts(request: str) -> list[str]:
    """Return up to MAX_FACTS verbatim prose fragments in request order."""
    without_code = _FENCE.sub("\n", request)
    facts: list[str] = []
    seen: set[tuple[str, ...]] = set()
    header = ""
    for line in without_code.splitlines():
        line = _LIST_MARKER.sub("", line).strip()
        if not line:
            header = ""  # a blank line ends a file section
            continue
        if _FILE_HEADER.match(_strip_markdown(line)):
            header = _strip_markdown(line)
            continue
        if line.startswith("|") or line.startswith("#"):
            continue
        for sentence in _SENTENCE_SPLIT.split(line):
            fragment = _shorten(_strip_markdown(sentence))
            if not _is_prose(fragment):
                continue
            if header:
                # Keep the file context, e.g. "pid_controller.py: Methods: reset() ..."
                fragment = f"{header} {fragment}"
            key = tuple(normalize_words(fragment))
            if key in seen:
                continue
            seen.add(key)
            facts.append(fragment)
            if len(facts) == MAX_FACTS:
                return facts
    return facts


def _words_in(text: str, request: str) -> bool:
    text_words = " ".join(normalize_words(text))
    request_words = " ".join(normalize_words(request))
    return bool(text_words) and f" {text_words} " in f" {request_words} "


def fact_is_grounded(fact: str, request: str) -> bool:
    """A fact is grounded when it appears in the request word for word.

    A fact with a file header ("pid_controller.py: Methods: ...") is grounded
    when the header and the remaining text each appear in the request.
    """
    if _words_in(fact, request):
        return True
    head, separator, rest = fact.partition(": ")
    return bool(separator) and _words_in(head, request) and _words_in(rest, request)


def build_fact_card(task_id: str, split: str, request: str) -> dict:
    facts = extract_facts(request)
    if len(facts) < 2:
        raise FactCardError(f"request for {task_id} yields fewer than two facts")
    for fact in facts:
        if not fact_is_grounded(fact, request):
            raise FactCardError(f"ungrounded fact for {task_id}: {fact!r}")
    return {
        "schema_version": SCHEMA_VERSION,
        "task_id": task_id,
        "split": split,
        "source": "current_request only (no skill text, no labels)",
        "facts": facts,
    }


def validate_fact_cards(cards: list[dict], base_cases: list[dict]) -> None:
    """Check coverage, uniqueness, and that every fact is grounded."""
    requests = {case["task_id"]: case["current_request"] for case in base_cases}
    seen: set[str] = set()
    for card in cards:
        task_id = card.get("task_id")
        if task_id not in requests:
            raise FactCardError(f"fact card for unknown task: {task_id}")
        if task_id in seen:
            raise FactCardError(f"duplicate fact card: {task_id}")
        seen.add(task_id)
        facts = card.get("facts")
        if not isinstance(facts, list) or len(facts) < 2:
            raise FactCardError(f"fact card for {task_id} needs at least two facts")
        for fact in facts:
            if not isinstance(fact, str) or not fact_is_grounded(fact, requests[task_id]):
                raise FactCardError(f"ungrounded fact for {task_id}: {fact!r}")
    missing = sorted(set(requests) - seen)
    if missing:
        raise FactCardError(f"missing fact cards: {missing[:5]}")


def load_fact_cards(path: Path) -> dict[str, dict]:
    cards: dict[str, dict] = {}
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                card = json.loads(line)
                cards[card["task_id"]] = card
    return cards


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-cases", type=Path, action="append")
    parser.add_argument("--output", type=Path, action="append")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    pairs = list(
        zip(
            args.base_cases
            or [
                Path("data/stage2/dev_no_history_cases.jsonl"),
                Path("data/stage2/test_no_history_cases.jsonl"),
            ],
            args.output
            or [
                Path("data/stage2/dev_fact_cards.jsonl"),
                Path("data/stage2/test_fact_cards.jsonl"),
            ],
        )
    )
    try:
        for base_path, output_path in pairs:
            base_cases = [
                json.loads(line)
                for line in base_path.read_text("utf-8").splitlines()
                if line.strip()
            ]
            cards = [
                build_fact_card(case["task_id"], case["split"], case["current_request"])
                for case in sorted(base_cases, key=lambda item: item["task_id"])
            ]
            validate_fact_cards(cards, base_cases)
            write_jsonl(output_path, cards)
            print(f"wrote {len(cards)} fact cards to {output_path}")
    except (OSError, KeyError, json.JSONDecodeError, FactCardError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
