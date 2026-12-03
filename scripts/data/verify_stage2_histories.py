#!/usr/bin/env python3
"""Verify generated Stage 2 histories and their separate metadata."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from scripts.data.generate_histories import read_json, read_jsonl
from src.evaluation.case_ids import case_id_problem
from scripts.data.history_quality import hard_issues, history_issues, target_only_terms, words
from scripts.data.history_tokenization import (
    accepted_token_range,
    count_history_tokens,
    find_history_leakage,
    load_transformers_tokenizer,
    validate_history_structure,
)


def validate_histories(
    cases: list[dict],
    metadata: list[dict],
    base_cases: list[dict],
    config: dict,
    *,
    expected_tasks: int,
    tokenizer: object | None,
    gold: list[dict] | None = None,
    dependent: list[dict] | None = None,
    allow_quality_fallback: bool = False,
) -> dict:
    """Validate completeness, structure, fidelity, length, leakage, and quality.

    Quality uses the same per-turn rules as the generator
    (scripts/data/history_quality.py). Gold skill names are only *reported*
    for manual review, because a Related history may legitimately use a
    domain word that also appears in a skill name.

    With ``dependent`` (the history-dependent request records), the cases are
    the separate diagnostic set: the final request is the dependent request,
    the conditions are ``dependent-no-history`` and ``dependent-related-*``,
    and every history must contain all removed details in its user turns.

    With ``allow_quality_fallback``, a history flagged ``quality_fallback`` in
    its metadata may break the quality preferences, but never a hard rule
    (``hard_issues``); its case ID and problems are listed in the report.
    """
    targets = config["proposal_requirements"]["target_lengths_tokens"]
    tolerance = config["implementation_decisions"]["length_tolerance_fraction"]
    base_by_task = {case["task_id"]: case for case in base_cases}
    original_by_task = {task_id: case["current_request"] for task_id, case in base_by_task.items()}
    required_by_task: dict[str, tuple[str, ...]] = {}
    if dependent is None:
        no_history = "no-history"
        expected_conditions = {no_history} | {
            f"{history_type}-{target}"
            for history_type in ("related", "unrelated")
            for target in targets
        }
        request_by_task = original_by_task
    else:
        no_history = "dependent-no-history"
        history_types = config["implementation_decisions"]["dependent_histories"]["history_types"]
        expected_conditions = {no_history} | {
            f"dependent-{history_type}-{target}"
            for history_type in history_types
            for target in targets
        }
        request_by_task = {}
        for record in dependent:
            task_id = record["task_id"]
            if task_id not in base_by_task:
                raise ValueError(f"unknown dependent task: {task_id}")
            request_by_task[task_id] = record["dependent_request"]
            required_by_task[task_id] = tuple(record["removed_details"])
        base_by_task = {task_id: base_by_task[task_id] for task_id in request_by_task}
    expected_total = expected_tasks * len(expected_conditions)
    if len(base_by_task) < expected_tasks:
        raise ValueError("not enough base cases for expected task count")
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
        problem = case_id_problem(case)
        if problem:
            raise ValueError(problem)
        if case_id in case_ids:
            raise ValueError(f"duplicate case_id: {case_id}")
        case_ids.add(case_id)
        if task_id not in base_by_task:
            raise ValueError(f"unknown source task: {task_id}")
        if case.get("current_request") != request_by_task[task_id]:
            raise ValueError(f"current_request changed for {case_id}")
        if case.get("split") != base_by_task[task_id]["split"]:
            raise ValueError(f"split changed for {case_id}")
        if condition not in expected_conditions:
            raise ValueError(f"unexpected condition: {condition}")
        task_conditions.setdefault(task_id, set()).add(condition)
        condition_counts[condition] += 1
        history = case.get("history")
        if condition == no_history:
            if history != []:
                raise ValueError(f"No History case is nonempty: {case_id}")
            continue
        validate_history_structure(history)
        generated_by_id[case_id] = case
        leakage_flags.extend(
            f"{flag}:{case_id}"
            for flag in find_history_leakage(history, case["current_request"])
        )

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

    config_id = config.get("config_id")
    quality_failures: list[str] = []
    message_counts: list[int] = []
    gold_names = _gold_skill_phrases(gold or [])
    gold_mentions: list[str] = []
    fallback_cases: dict[str, list[str]] = {}
    for case_id, case in generated_by_id.items():
        record = metadata_by_id[case_id]
        if record.get("status") != "success":
            raise ValueError(f"non-success metadata: {case_id}")
        if config_id is not None and record.get("config_id") != config_id:
            raise ValueError(
                f"{case_id} was generated by {record.get('config_id')!r}, "
                f"not the active {config_id!r}"
            )
        history = case["history"]
        message_counts.append(len(history))
        own_request = case["current_request"]
        forbidden: set[str] | None = None
        source_request = original_by_task[case["task_id"]]
        required = required_by_task.get(case["task_id"], ())
        if required:
            positions = record.get("required_fact_message_index")
            if not isinstance(positions, dict) or set(positions) != set(required):
                raise ValueError(f"required-fact positions missing for {case_id}")
        if case["condition_id"].startswith("unrelated"):
            donor_id = record.get("donor_task_id")
            if donor_id not in base_by_task:
                raise ValueError(f"unknown donor for {case_id}: {donor_id}")
            source_request = base_by_task[donor_id]["current_request"]
            forbidden = target_only_terms(own_request, source_request)
        issues = history_issues(
            history,
            source_request=source_request,
            forbidden_terms=forbidden,
            required_facts=required,
        )
        if record.get("quality_fallback"):
            if not allow_quality_fallback:
                raise ValueError(
                    f"{case_id} is a flagged quality-fallback history; "
                    "pass --allow-quality-fallback to accept it"
                )
            fallback_cases[case_id] = issues
            issues = hard_issues(issues)
        quality_failures.extend(f"{case_id} {issue}" for issue in issues)
        text = " " + " ".join(words(" ".join(m["content"] for m in history))) + " "
        for phrase in gold_names.get(case["task_id"], []):
            if f" {phrase} " in text:
                gold_mentions.append(f"{case_id}: '{phrase}'")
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
    if quality_failures:
        raise ValueError(
            f"{len(quality_failures)} quality problems, e.g. {quality_failures[:5]}"
        )
    return {
        "tasks": expected_tasks,
        "cases": len(cases),
        "generated_histories": len(generated_by_id),
        "condition_counts": dict(sorted(condition_counts.items())),
        "tokenizer_recounted": tokenizer is not None,
        "leakage_flags": 0,
        "quality_failures": 0,
        "messages_per_history": {
            "min": min(message_counts, default=0),
            "max": max(message_counts, default=0),
        },
        "gold_checked": gold is not None,
        "dependent_requests": dependent is not None,
        "quality_fallback_histories": len(fallback_cases),
        "quality_fallback_issues_for_review": dict(sorted(fallback_cases.items())),
        "gold_skill_name_mentions_for_review": gold_mentions,
    }


def _gold_skill_phrases(gold: list[dict]) -> dict[str, list[str]]:
    """Turn gold IDs such as 'gt/hex-grid-spatial' into 'hex grid spatial'."""
    phrases: dict[str, list[str]] = {}
    for record in gold:
        names = []
        for skill_id in record.get("core_gt_ids", []):
            phrase = " ".join(words(skill_id.split("/", 1)[-1]))
            if phrase.count(" ") >= 1:
                names.append(phrase)
        phrases[record["task_id"]] = names
    return phrases


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True)
    parser.add_argument("--base-cases", type=Path, required=True)
    parser.add_argument("--expected-tasks", type=int, required=True)
    parser.add_argument(
        "--config", type=Path, default=Path("data/config/history_generation_v1.json")
    )
    parser.add_argument(
        "--gold",
        type=Path,
        help="optional gold file; skill-name mentions are reported for review only",
    )
    parser.add_argument(
        "--dependent-requests",
        type=Path,
        help="verify the separate history-dependent case file against these requests",
    )
    parser.add_argument(
        "--allow-quality-fallback",
        action="store_true",
        help="accept histories flagged quality_fallback if they break no hard rule",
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
            gold=read_jsonl(args.gold) if args.gold else None,
            dependent=read_jsonl(args.dependent_requests) if args.dependent_requests else None,
            allow_quality_fallback=args.allow_quality_fallback,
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
