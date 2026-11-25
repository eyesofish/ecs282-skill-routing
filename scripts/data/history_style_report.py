#!/usr/bin/env python3
"""Count known style problems in generated histories (for review, not a gate).

The numbers make generator versions comparable on the same dev tasks. They
were introduced after the v3.3 dev run, whose manual review found prompt
meta-talk, user turns that sound like the assistant, and monotone openings.
The hard checks that reject such turns live in history_quality.py; this
report also counts softer signals (opening words) that are not rejected.

    python -m scripts.data.history_style_report --cases data/stage2/provisional/dev15_v3.3_cases.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from scripts.data.history_quality import (
    ASSISTANT_PHRASES,
    MARKDOWN_LIST,
    META_TALK,
    PROMPT_ECHO,
    USER_ACKNOWLEDGEMENT,
)


_FIRST_WORD = re.compile(r"[A-Za-z']+")
_POLITE_OPENING = re.compile(r"^\W*(?:could|would|can) you\b", re.IGNORECASE)


def first_word(text: str) -> str:
    match = _FIRST_WORD.search(text)
    return match.group(0).lower() if match else ""


def style_report(cases: list[dict]) -> dict:
    histories = [case for case in cases if case.get("history")]
    turn_counts: Counter[str] = Counter()
    history_counts: Counter[str] = Counter()
    user_openers: Counter[str] = Counter()
    assistant_openers: Counter[str] = Counter()
    first_turn_bad = 0
    user_turns = assistant_turns = 0
    examples: dict[str, list[str]] = {}

    def hit(name: str, case_id: str, index: int, text: str, seen: set[str]) -> None:
        turn_counts[name] += 1
        seen.add(name)
        bucket = examples.setdefault(name, [])
        if len(bucket) < 3:
            bucket.append(f"{case_id} #{index}: {text[:140]}")

    for case in histories:
        seen: set[str] = set()
        for index, message in enumerate(case["history"]):
            text = message["content"]
            if META_TALK.search(text):
                hit("meta_talk", case["case_id"], index, text, seen)
            if PROMPT_ECHO.search(text):
                hit("prompt_echo", case["case_id"], index, text, seen)
            if MARKDOWN_LIST.search(text):
                hit("markdown_list", case["case_id"], index, text, seen)
            if message["role"] == "user":
                user_turns += 1
                user_openers[first_word(text)] += 1
                ack = USER_ACKNOWLEDGEMENT.match(text)
                assistant_like = ASSISTANT_PHRASES.search(text)
                if ack:
                    hit("user_acknowledgement_opening", case["case_id"], index, text, seen)
                if assistant_like:
                    hit("user_sounds_like_assistant", case["case_id"], index, text, seen)
                if _POLITE_OPENING.match(text):
                    turn_counts["user_could_would_you_opening"] += 1
                if index == 0 and (ack or assistant_like):
                    first_turn_bad += 1
            else:
                assistant_turns += 1
                assistant_openers[first_word(text)] += 1
        for name in seen:
            history_counts[name] += 1

    def share(count: int, total: int) -> float:
        return round(count / total, 3) if total else 0.0

    return {
        "histories": len(histories),
        "user_turns": user_turns,
        "assistant_turns": assistant_turns,
        "histories_with": dict(sorted(history_counts.items())),
        "turns_with": dict(sorted(turn_counts.items())),
        "first_user_turn_acknowledgement_or_assistant_like": first_turn_bad,
        "user_could_would_you_share": share(
            turn_counts["user_could_would_you_opening"], user_turns
        ),
        "top_user_openers": user_openers.most_common(5),
        "top_assistant_openers": assistant_openers.most_common(5),
        "examples": examples,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        cases = [
            json.loads(line)
            for line in args.cases.read_text("utf-8").splitlines()
            if line.strip()
        ]
    except (OSError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    report = style_report(cases)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
