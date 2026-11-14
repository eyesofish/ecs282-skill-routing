#!/usr/bin/env python3
"""Count and validate fixed-history lengths with the configured tokenizer."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Protocol


class Tokenizer(Protocol):
    """Minimal tokenizer interface used by the length validator."""

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]: ...


class HistoryValidationError(ValueError):
    """Raised when a history does not match the canonical message structure."""


LEAKAGE_PATTERNS = (
    re.compile(r"\bground[ -]?truth\b", re.IGNORECASE),
    re.compile(r"\bskill[ _-]?id\b", re.IGNORECASE),
    re.compile(r"\bgt/[a-z0-9_-]+\b", re.IGNORECASE),
)


def accepted_token_range(target_tokens: int, tolerance_fraction: float) -> tuple[int, int]:
    """Return inclusive integer bounds for a target and fractional tolerance."""
    if target_tokens <= 0:
        raise ValueError("target_tokens must be positive")
    if not 0 <= tolerance_fraction < 1:
        raise ValueError("tolerance_fraction must be in [0, 1)")
    lower = math.ceil(target_tokens * (1 - tolerance_fraction))
    upper = math.floor(target_tokens * (1 + tolerance_fraction))
    return lower, upper


def validate_history_structure(history: object) -> list[dict[str, str]]:
    """Validate canonical alternating user/assistant history messages."""
    if not isinstance(history, list) or not history:
        raise HistoryValidationError("history must be a nonempty list")
    validated: list[dict[str, str]] = []
    expected_role = "user"
    for index, message in enumerate(history):
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            raise HistoryValidationError(
                f"message {index} must contain exactly role and content"
            )
        role = message["role"]
        content = message["content"]
        if role != expected_role:
            raise HistoryValidationError(
                f"message {index} has role {role!r}; expected {expected_role!r}"
            )
        if not isinstance(content, str) or not content.strip():
            raise HistoryValidationError(f"message {index} has empty content")
        validated.append({"role": role, "content": content})
        expected_role = "assistant" if expected_role == "user" else "user"
    if validated[-1]["role"] != "assistant":
        raise HistoryValidationError("history must end with an assistant message")
    return validated


def count_history_tokens(history: object, tokenizer: Tokenizer) -> int:
    """Count content tokens only, independently for each history message."""
    messages = validate_history_structure(history)
    return sum(
        len(tokenizer.encode(message["content"], add_special_tokens=False))
        for message in messages
    )


def find_history_leakage(history: object, current_request: str) -> list[str]:
    """Return deterministic flags for answer-management text in a history."""
    messages = validate_history_structure(history)
    joined = "\n".join(message["content"] for message in messages)
    flags: list[str] = []
    if current_request.strip() in joined:
        flags.append("verbatim-current-request")
    flags.extend(
        pattern.pattern for pattern in LEAKAGE_PATTERNS if pattern.search(joined)
    )
    return flags


def load_transformers_tokenizer(model_id: str, revision: str) -> Tokenizer:
    """Load the pinned Hugging Face tokenizer only when the CLI needs it."""
    try:
        from transformers import AutoTokenizer
    except ImportError as error:
        raise RuntimeError(
            "transformers is required; install requirements-history.txt"
        ) from error
    return AutoTokenizer.from_pretrained(model_id, revision=revision)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history_json", type=Path, help="JSON file containing a history array")
    parser.add_argument("--target", type=int, required=True)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("data/config/history_generation_v1.json"),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        config = json.loads(args.config.read_text("utf-8"))
        decisions = config["implementation_decisions"]
        history = json.loads(args.history_json.read_text("utf-8"))
        tokenizer = load_transformers_tokenizer(
            decisions["tokenizer_id"], decisions["tokenizer_revision"]
        )
        actual = count_history_tokens(history, tokenizer)
        lower, upper = accepted_token_range(
            args.target, decisions["length_tolerance_fraction"]
        )
    except (OSError, KeyError, json.JSONDecodeError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    accepted = lower <= actual <= upper
    print(
        json.dumps(
            {
                "target_tokens": args.target,
                "accepted_min": lower,
                "accepted_max": upper,
                "actual_tokens": actual,
                "accepted": accepted,
            },
            indent=2,
        )
    )
    return 0 if accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
