#!/usr/bin/env python3
"""Verify Stage 1 cases, separate labels, source fidelity, and Hard-pool IDs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator


def fail(message: str) -> int:
    print(f"FAILED: {message}", file=sys.stderr)
    return 1


def read_jsonl(path: Path) -> list[dict]:
    records: list[dict] = []
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                raise ValueError(f"blank line at {path}:{line_number}")
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"non-object at {path}:{line_number}")
            records.append(value)
    return records


def read_candidate_ids(path: Path) -> set[str]:
    candidate_ids: set[str] = set()
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                raise ValueError(f"blank line at {path}:{line_number}")
            value = json.loads(line)
            skill_id = value.get("skill_id") if isinstance(value, dict) else None
            if not isinstance(skill_id, str) or not skill_id:
                raise ValueError(f"missing skill_id at {path}:{line_number}")
            if skill_id in candidate_ids:
                raise ValueError(f"duplicate skill_id at {path}:{line_number}")
            candidate_ids.add(skill_id)
    return candidate_ids


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("data/stage1/dev_cases.jsonl"))
    parser.add_argument("--gold", type=Path, default=Path("data/stage1/dev_gold.jsonl"))
    parser.add_argument(
        "--tasks", type=Path, default=Path("data/raw/eval_core/tasks.jsonl")
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=Path("data/processed/candidates.jsonl"),
    )
    parser.add_argument(
        "--case-schema", type=Path, default=Path("contracts/v1/case.schema.json")
    )
    parser.add_argument(
        "--gold-schema",
        type=Path,
        default=Path("contracts/v1/gold-label.schema.json"),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        cases = read_jsonl(args.cases)
        gold = read_jsonl(args.gold)
        tasks = {row["task_id"]: row for row in read_jsonl(args.tasks)}
        candidate_ids = read_candidate_ids(args.candidates)
        case_validator = Draft202012Validator(
            json.loads(args.case_schema.read_text("utf-8"))
        )
        gold_validator = Draft202012Validator(
            json.loads(args.gold_schema.read_text("utf-8"))
        )
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        return fail(str(error))

    if not 3 <= len(cases) <= 5:
        return fail(f"expected 3-5 cases, found {len(cases)}")
    if len(gold) != len(cases):
        return fail(f"case/gold count mismatch: {len(cases)} vs {len(gold)}")
    if len({case["case_id"] for case in cases}) != len(cases):
        return fail("duplicate case_id")
    if len({case["task_id"] for case in cases}) != len(cases):
        return fail("duplicate task_id in Stage 1 cases")

    gold_by_task = {record["task_id"]: record for record in gold}
    if len(gold_by_task) != len(gold):
        return fail("duplicate task_id in gold records")

    forbidden_case_fields = {
        "skill_names",
        "core_gt_ids",
        "gt_skill_ids",
        "relevance",
        "answer",
        "labels",
    }
    single_count = 0
    multi_count = 0
    try:
        for case in cases:
            case_validator.validate(case)
            if forbidden_case_fields & set(case):
                return fail(f"answer field leaked into case {case['case_id']}")
            if case["split"] != "dev" or case["condition_id"] != "no-history":
                return fail(f"invalid Stage 1 condition for {case['case_id']}")
            if case["history"] != []:
                return fail(f"Stage 1 history is not empty for {case['case_id']}")
            source_task = tasks.get(case["task_id"])
            if source_task is None:
                return fail(f"source task missing for {case['case_id']}")
            if case["current_request"] != source_task.get("instruction_text"):
                return fail(f"request changed for {case['case_id']}")

            label = gold_by_task.get(case["task_id"])
            if label is None:
                return fail(f"gold record missing for {case['case_id']}")
            gold_validator.validate(label)
            referenced_ids = set(label["core_gt_ids"]) | set(label["relevance"])
            missing_ids = referenced_ids - candidate_ids
            if missing_ids:
                return fail(
                    f"gold IDs outside candidate pool for {case['case_id']}: "
                    f"{sorted(missing_ids)}"
                )
            if len(label["core_gt_ids"]) == 1:
                single_count += 1
            else:
                multi_count += 1
    except Exception as error:
        return fail(str(error))

    if single_count == 0 or multi_count == 0:
        return fail("selection does not include both single- and multi-core tasks")

    print("Stage 1 case/gold verification passed")
    print(f"cases: {len(cases)}")
    print(f"gold records: {len(gold)}")
    print(f"single-core tasks: {single_count}")
    print(f"multi-core tasks: {multi_count}")
    print(f"candidate IDs checked: {len(candidate_ids)}")
    print("answer fields in cases: 0")
    print("requests identical to source: yes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
