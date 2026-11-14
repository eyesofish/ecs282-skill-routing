#!/usr/bin/env python3
"""Verify generated Stage 2 histories and their separate metadata."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

from scripts.data.generate_histories import read_json, read_jsonl
from scripts.data.history_tokenization import (
    accepted_token_range,
    count_history_tokens,
    load_transformers_tokenizer,
    validate_history_structure,
)


LEAKAGE_PATTERNS = (
    re.compile(r"\bground[ -]?truth\b", re.IGNORECASE),
    re.compile(r"\bskill[ _-]?id\b", re.IGNORECASE),
    re.compile(r"\bgt/[a-z0-9_-]+\b", re.IGNORECASE),
)


def validate_histories(
    cases: list[dict],
    metadata: list[dict],
    base_cases: list[dict],
    config: dict,
    *,
    expected_tasks: int,
    tokenizer: object | None,
) -> dict:
    """Validate completeness, structure, fidelity, length, and obvious leakage."""
    targets = config["proposal_requirements"]["target_lengths_tokens"]
    tolerance = config["implementation_decisions"]["length_tolerance_fraction"]
    expected_conditions = {"no-history"} | {
        f"{history_type}-{target}"
        for history_type in ("related", "unrelated")
        for target in targets
    }
    expected_total = expected_tasks * len(expected_conditions)
    if len(base_cases) < expected_tasks:
        raise ValueError("not enough base cases for expected task count")
    base_by_task = {case["task_id"]: case for case in base_cases}
    case_ids: set[str] = set()
    condition_counts: Counter[str] = Counter()
    task_conditions: dict[str, set[str]] = {}
    generated_by_id: dict[str, dict] = {}
    leakage_flags: list[str] = []
    for case in cases:
        case_id = case.get("case_id")
        task_id = case.get("task_id")
        condition = case.get("condition_id")
        if not all(isinstance(item, str) for item in (case_id, task_id, condition)):
            raise ValueError("case is missing string identifiers")
        if case_id in case_ids:
            raise ValueError(f"duplicate case_id: {case_id}")
        case_ids.add(case_id)
        if task_id not in base_by_task:
            raise ValueError(f"unknown source task: {task_id}")
        if case.get("current_request") != base_by_task[task_id]["current_request"]:
            raise ValueError(f"current_request changed for {case_id}")
        if case.get("split") != base_by_task[task_id]["split"]:
            raise ValueError(f"split changed for {case_id}")
        if condition not in expected_conditions:
            raise ValueError(f"unexpected condition: {condition}")
        task_conditions.setdefault(task_id, set()).add(condition)
        condition_counts[condition] += 1
        history = case.get("history")
        if condition == "no-history":
            if history != []:
                raise ValueError(f"No History case is nonempty: {case_id}")
            continue
        validate_history_structure(history)
        generated_by_id[case_id] = case
        joined = "\n".join(message["content"] for message in history)
        if case["current_request"].strip() in joined:
            leakage_flags.append(f"verbatim-current-request:{case_id}")
        for pattern in LEAKAGE_PATTERNS:
            if pattern.search(joined):
                leakage_flags.append(f"{pattern.pattern}:{case_id}")

    if len(cases) != expected_total:
        raise ValueError(f"found {len(cases)} cases; expected {expected_total}")
    if len(task_conditions) != expected_tasks:
        raise ValueError(f"found {len(task_conditions)} tasks; expected {expected_tasks}")
    for task_id, conditions in task_conditions.items():
        if conditions != expected_conditions:
            missing = sorted(expected_conditions - conditions)
            raise ValueError(f"task {task_id} is missing conditions: {missing}")

    metadata_by_id: dict[str, dict] = {}
    for record in metadata:
        case_id = record.get("case_id")
        if not isinstance(case_id, str) or case_id in metadata_by_id:
            raise ValueError(f"invalid or duplicate metadata case_id: {case_id}")
        if "history" in record:
            raise ValueError(f"metadata unexpectedly contains history: {case_id}")
        metadata_by_id[case_id] = record
    if set(metadata_by_id) != set(generated_by_id):
        raise ValueError("metadata IDs do not exactly match generated case IDs")

    for case_id, case in generated_by_id.items():
        record = metadata_by_id[case_id]
        if record.get("status") != "success":
            raise ValueError(f"non-success metadata: {case_id}")
        target = record.get("target_tokens")
        actual = record.get("actual_tokens")
        if target not in targets or not isinstance(actual, int):
            raise ValueError(f"invalid token metadata: {case_id}")
        lower, upper = accepted_token_range(target, tolerance)
        if not lower <= actual <= upper:
            raise ValueError(f"metadata token count outside range: {case_id}")
        if tokenizer is not None:
            recounted = count_history_tokens(case["history"], tokenizer)
            if recounted != actual:
                raise ValueError(
                    f"token recount differs for {case_id}: {recounted} != {actual}"
                )
    if leakage_flags:
        raise ValueError(f"possible leakage found: {leakage_flags[:5]}")
    return {
        "tasks": expected_tasks,
        "cases": len(cases),
        "generated_histories": len(generated_by_id),
        "condition_counts": dict(sorted(condition_counts.items())),
        "tokenizer_recounted": tokenizer is not None,
        "leakage_flags": 0,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--base-cases", type=Path, required=True)
    parser.add_argument("--expected-tasks", type=int, required=True)
    parser.add_argument(
        "--config", type=Path, default=Path("data/config/history_generation_v1.json")
    )
    parser.add_argument("--skip-tokenizer", action="store_true")
    parser.add_argument("--report", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        config = read_json(args.config)
        if not isinstance(config, dict):
            raise ValueError("config must be an object")
        tokenizer = None
        if not args.skip_tokenizer:
            decisions = config["implementation_decisions"]
            tokenizer = load_transformers_tokenizer(
                decisions["tokenizer_id"], decisions["tokenizer_revision"]
            )
        report = validate_histories(
            read_jsonl(args.cases),
            read_jsonl(args.metadata),
            read_jsonl(args.base_cases),
            config,
            expected_tasks=args.expected_tasks,
            tokenizer=tokenizer,
        )
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(report, indent=2) + "\n", "utf-8")
    except (OSError, KeyError, RuntimeError, ValueError, json.JSONDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("Stage 2 generated-history verification passed")
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
