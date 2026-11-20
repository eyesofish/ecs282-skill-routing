#!/usr/bin/env python3
"""Verify versioned history-generation decisions without loading a model."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from scripts.data.history_tokenization import accepted_token_range


ACTIVE_CONFIG_ID = "history-generation-v3.4"
EXPECTED_TARGETS = [500, 2000, 4000]
EXPECTED_CASES = 420
REQUIRED_TURN_PLACEHOLDERS = {
    "{{PROJECT_NOTES}}",
    "{{RECENT_MESSAGES}}",
    "{{SPEAKER}}",
    "{{TURN_GOAL}}",
    "{{TARGET_WORDS}}",
    "{{MAX_WORDS}}",
}
# The v3 turn prompt must never receive the target request directly.
FORBIDDEN_TURN_PLACEHOLDERS = {"{{CURRENT_REQUEST}}", "{{DONOR_REQUEST}}"}
REQUIRED_GENERATION_KEYS = {
    "do_sample",
    "repetition_penalty",
    "extra_new_tokens",
    "words_per_token",
    "recent_messages",
    "max_turns",
    "max_turn_attempts",
    "max_extension_attempts",
    "max_history_attempts",
    "turn_tokens",
    "retry_sampling",
}


class ConfigError(ValueError):
    """Raised when the history-generation configuration is inconsistent."""


def _read(path: Path) -> str:
    try:
        return path.read_text("utf-8")
    except OSError as error:
        raise ConfigError(f"cannot read {path}: {error}") from error


def verify_config(config: dict, repository_root: Path) -> list[tuple[int, int]]:
    """Validate required decisions and return the three accepted ranges."""
    proposal = config.get("proposal_requirements")
    decisions = config.get("implementation_decisions")
    if not isinstance(proposal, dict) or not isinstance(decisions, dict):
        raise ConfigError("missing proposal_requirements or implementation_decisions")
    if config.get("config_id") != ACTIVE_CONFIG_ID:
        raise ConfigError(f"active config_id must be {ACTIVE_CONFIG_ID}")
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
    if not isinstance(generation, dict):
        raise ConfigError("generation settings are missing")
    missing = sorted(REQUIRED_GENERATION_KEYS - set(generation))
    if missing:
        raise ConfigError(f"generation settings missing: {missing}")
    if generation["do_sample"] is not False:
        raise ConfigError("first attempts must use deterministic greedy decoding")
    retry = generation["retry_sampling"]
    if (
        not isinstance(retry, dict)
        or not 0 < retry.get("temperature", 0) <= 1.5
        or not 0 < retry.get("top_p", 0) <= 1
    ):
        raise ConfigError("retry_sampling needs temperature in (0, 1.5] and top_p in (0, 1]")
    if "min_new_tokens" in generation:
        raise ConfigError("min_new_tokens must not be used (it caused junk in the pilot)")
    for role in ("user", "assistant"):
        turn = generation["turn_tokens"].get(role, {})
        if not 0 < turn.get("min", 0) <= turn.get("target", 0) <= turn.get("max", 0):
            raise ConfigError(f"{role} turn tokens must satisfy 0 < min <= target <= max")
    turns = generation["turn_tokens"]
    smallest_window = accepted_token_range(EXPECTED_TARGETS[0], tolerance)
    if turns["user"]["min"] + turns["assistant"]["min"] >= smallest_window[0]:
        raise ConfigError("turn minimums are too large for the 500-token target")

    prompts = decisions.get("prompts")
    if not isinstance(prompts, dict):
        raise ConfigError("prompt paths are missing")
    turn_prompt = _read(repository_root / str(prompts.get("turn")))
    absent = sorted(item for item in REQUIRED_TURN_PLACEHOLDERS if item not in turn_prompt)
    if absent:
        raise ConfigError(f"turn prompt missing placeholders: {absent}")
    exposed = sorted(item for item in FORBIDDEN_TURN_PLACEHOLDERS if item in turn_prompt)
    if exposed:
        raise ConfigError(f"turn prompt must not expose raw requests: {exposed}")
    try:
        skeleton = json.loads(_read(repository_root / str(prompts.get("skeleton"))))
    except json.JSONDecodeError as error:
        raise ConfigError(f"skeleton is not valid JSON: {error}") from error
    user_goals = skeleton.get("user_goals")
    if not isinstance(user_goals, list) or len(user_goals) < 2:
        raise ConfigError("skeleton needs at least two user goals")
    if not all(isinstance(goal, str) and "{fact}" in goal for goal in user_goals):
        raise ConfigError("every user goal must contain {fact}")
    if not skeleton.get("assistant_goals") or not skeleton.get("extension_goal"):
        raise ConfigError("skeleton needs assistant goals and an extension goal")
    required_goal = skeleton.get("required_facts_goal")
    if not isinstance(required_goal, str) or "{required}" not in required_goal:
        raise ConfigError("skeleton needs a required_facts_goal containing {required}")
    if not skeleton.get("assistant_summary_goal"):
        raise ConfigError("skeleton needs an assistant_summary_goal")
    summary_every = skeleton.get("summary_every")
    if not isinstance(summary_every, int) or summary_every < 2:
        raise ConfigError("summary_every must be an integer >= 2")
    if not all(goal.lower().startswith(("ask", "as someone", "say", "introduce"))
               for goal in user_goals):
        raise ConfigError("every user goal must ask the user to ask a question")

    dependent = decisions.get("dependent_histories")
    if not isinstance(dependent, dict):
        raise ConfigError("dependent_histories settings are missing")
    types = dependent.get("history_types")
    if not isinstance(types, list) or not types or set(types) - {"related"}:
        raise ConfigError("dependent histories support only the related type")
    if not (repository_root / str(dependent.get("requests"))).exists():
        raise ConfigError(f"dependent request file not found: {dependent.get('requests')}")

    fact_cards = decisions.get("fact_cards")
    if not isinstance(fact_cards, dict) or set(fact_cards) != {"dev", "test"}:
        raise ConfigError("fact_cards must list dev and test paths")
    for path in fact_cards.values():
        if not (repository_root / path).exists():
            raise ConfigError(f"fact card file not found: {path}")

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
    print(f"config: {config['config_id']}")
    print(f"model: {config['implementation_decisions']['model_id']}")
    print(f"revision: {config['implementation_decisions']['model_revision']}")
    print(f"targets: {EXPECTED_TARGETS}")
    print(f"accepted ranges: {ranges}")
    print(f"expected main cases: {EXPECTED_CASES}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
