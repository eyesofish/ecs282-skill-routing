#!/usr/bin/env python3
"""Verify versioned history-generation decisions without loading a model."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from scripts.data.history_tokenization import accepted_token_range


EXPECTED_TARGETS = [500, 2000, 4000]
EXPECTED_CASES = 420
REQUIRED_PROMPT_PLACEHOLDERS = {
    "related": {
        "{{CURRENT_REQUEST}}",
        "{{CONVERSATION_SO_FAR}}",
        "{{MESSAGE_INDEX}}",
        "{{MESSAGE_ROLE}}",
        "{{MIN_MESSAGE_TOKENS}}",
        "{{MAX_MESSAGE_TOKENS}}",
    },
    "unrelated": {
        "{{DONOR_REQUEST}}",
        "{{CURRENT_REQUEST}}",
        "{{CONVERSATION_SO_FAR}}",
        "{{MESSAGE_INDEX}}",
        "{{MESSAGE_ROLE}}",
        "{{MIN_MESSAGE_TOKENS}}",
        "{{MAX_MESSAGE_TOKENS}}",
    },
}


class ConfigError(ValueError):
    """Raised when the history-generation configuration is inconsistent."""


def verify_config(config: dict, repository_root: Path) -> list[tuple[int, int]]:
    """Validate required decisions and return the three accepted ranges."""
    proposal = config.get("proposal_requirements")
    decisions = config.get("implementation_decisions")
    if not isinstance(proposal, dict) or not isinstance(decisions, dict):
        raise ConfigError("missing proposal_requirements or implementation_decisions")
    if config.get("config_id") != "history-generation-v2":
        raise ConfigError("active config_id must be history-generation-v2")
    if proposal.get("history_types") != ["related", "unrelated"]:
        raise ConfigError("history types must be related and unrelated")
    if proposal.get("target_lengths_tokens") != EXPECTED_TARGETS:
        raise ConfigError(f"target lengths must be {EXPECTED_TARGETS}")
    if proposal.get("include_no_history") is not True:
        raise ConfigError("No History baseline must be enabled")
    if proposal.get("expected_cases") != EXPECTED_CASES:
        raise ConfigError(f"expected_cases must be {EXPECTED_CASES}")

    model_id = decisions.get("model_id")
    if model_id != "Qwen/Qwen2.5-3B-Instruct":
        raise ConfigError("model must use Qwen2.5-3B-Instruct")
    if decisions.get("tokenizer_id") != model_id:
        raise ConfigError("model and tokenizer IDs must match")
    for field in ("model_revision", "tokenizer_revision"):
        value = decisions.get(field)
        if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
            raise ConfigError(f"{field} must be a pinned 40-character commit")
    if decisions["model_revision"] != decisions["tokenizer_revision"]:
        raise ConfigError("model and tokenizer revisions must match")

    tolerance = decisions.get("length_tolerance_fraction")
    if tolerance != 0.05:
        raise ConfigError("history length tolerance must be 0.05")
    if decisions.get("seed") != 282:
        raise ConfigError("history generation seed must be 282")
    generation = decisions.get("generation")
    if not isinstance(generation, dict) or generation.get("do_sample") is not False:
        raise ConfigError("v2 generation must use deterministic greedy decoding")
    if generation.get("max_attempts") != 4:
        raise ConfigError("v2 generation must allow four attempts per history")

    prompts = decisions.get("prompts")
    if not isinstance(prompts, dict):
        raise ConfigError("prompt paths are missing")
    for history_type, placeholders in REQUIRED_PROMPT_PLACEHOLDERS.items():
        relative_path = prompts.get(history_type)
        if not isinstance(relative_path, str):
            raise ConfigError(f"missing {history_type} prompt path")
        prompt_path = repository_root / relative_path
        try:
            prompt = prompt_path.read_text("utf-8")
        except OSError as error:
            raise ConfigError(f"cannot read prompt {prompt_path}: {error}") from error
        missing = sorted(item for item in placeholders if item not in prompt)
        if missing:
            raise ConfigError(f"{history_type} prompt missing placeholders: {missing}")

    return [accepted_token_range(target, tolerance) for target in EXPECTED_TARGETS]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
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
        ranges = verify_config(config, Path.cwd())
    except (OSError, json.JSONDecodeError, ConfigError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("history-generation configuration verification passed")
    print(f"model: {config['implementation_decisions']['model_id']}")
    print(f"revision: {config['implementation_decisions']['model_revision']}")
    print(f"targets: {EXPECTED_TARGETS}")
    print(f"accepted ranges: {ranges}")
    print(f"expected main cases: {EXPECTED_CASES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
