#!/usr/bin/env python3
"""Verify the fixed Stage 1 cases and gold labels against the pinned source.

The check rebuilds the expected cases and gold labels from the pinned dataset
and the fixed selection (data/config/stage1_dev_selection.json) with the same
code that produced them, and requires the files to match exactly, apart from
line order. It catches a case_id pointing to another task, gold labels copied
from another task, and missing or extra tasks.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # allow `python scripts/data/verify_stage1_cases.py`
    sys.path.insert(0, str(ROOT))

from jsonschema import Draft202012Validator  # noqa: E402

from scripts.data.create_stage1_cases import (  # noqa: E402
    CasePreparationError,
    create_records,
)
from src.evaluation.case_ids import case_id_problem  # noqa: E402


FORBIDDEN_CASE_FIELDS = {
    "skill_names", "core_gt_ids", "gt_skill_ids", "relevance", "answer", "labels",
}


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


def keyed_by_task(records: list[dict], label: str, problems: list[str]) -> dict[str, dict]:
    keyed: dict[str, dict] = {}
    for record in records:
        task_id = record.get("task_id")
        if not isinstance(task_id, str):
            problems.append(f"{label} record without a string task_id")
        elif task_id in keyed:
            problems.append(f"duplicate task_id {task_id!r} in {label}")
        else:
            keyed[task_id] = record
    return keyed


def verify_stage1(
    cases: list[dict],
    gold: list[dict],
    *,
    selection: list[str],
    tasks: dict[str, dict],
    relevance: dict,
    candidate_ids: set[str],
    case_validator: Draft202012Validator,
    gold_validator: Draft202012Validator,
) -> list[str]:
    """Return every problem found; an empty list means the files are valid."""
    problems: list[str] = []

    case_ids = [case.get("case_id") for case in cases]
    if len(case_ids) != len(set(map(str, case_ids))):
        problems.append("duplicate case_id")
    for case in cases:
        for error in case_validator.iter_errors(case):
            problems.append(f"case {case.get('case_id')!r} breaks the case schema: {error.message}")
        leaked = FORBIDDEN_CASE_FIELDS & set(case)
        if leaked:
            problems.append(f"answer field {sorted(leaked)} in case {case.get('case_id')!r}")
        problem = case_id_problem(case)
        if problem:
            problems.append(problem)
    for record in gold:
        for error in gold_validator.iter_errors(record):
            problems.append(f"gold {record.get('task_id')!r} breaks the gold schema: {error.message}")

    cases_by_task = keyed_by_task(cases, "cases", problems)
    gold_by_task = keyed_by_task(gold, "gold", problems)
    expected_tasks = set(selection)
    for label, found in (("cases", set(cases_by_task)), ("gold", set(gold_by_task))):
        missing = sorted(expected_tasks - found)
        extra = sorted(found - expected_tasks)
        if missing:
            problems.append(f"{label} are missing fixed Stage 1 tasks: {missing}")
        if extra:
            problems.append(f"{label} contain tasks outside the fixed selection: {extra}")

    try:
        expected_cases, expected_gold, _ = create_records(
            selection, tasks, relevance, candidate_ids
        )
    except CasePreparationError as error:
        problems.append(f"cannot rebuild expected records from the source: {error}")
        return problems

    for expected in expected_cases:
        task_id = expected["task_id"]
        actual = cases_by_task.get(task_id)
        if actual is not None and actual != expected:
            fields = sorted(
                key for key in set(actual) | set(expected) if actual.get(key) != expected.get(key)
            )
            problems.append(f"case for task {task_id!r} differs from the source in {fields}")
    for expected in expected_gold:
        task_id = expected["task_id"]
        actual = gold_by_task.get(task_id)
        if actual is not None and actual != expected:
            fields = sorted(
                key for key in set(actual) | set(expected) if actual.get(key) != expected.get(key)
            )
            problems.append(f"gold for task {task_id!r} differs from the source labels in {fields}")
    return problems


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=ROOT / "data/stage1/dev_cases.jsonl")
    parser.add_argument("--gold", type=Path, default=ROOT / "data/stage1/dev_gold.jsonl")
    parser.add_argument(
        "--selection", type=Path, default=ROOT / "data/config/stage1_dev_selection.json"
    )
    parser.add_argument("--tasks", type=Path, default=ROOT / "data/raw/eval_core/tasks.jsonl")
    parser.add_argument(
        "--relevance", type=Path, default=ROOT / "data/raw/eval_core/relevance.json"
    )
    parser.add_argument(
        "--candidates", type=Path, default=ROOT / "data/processed/candidates.jsonl"
    )
    parser.add_argument(
        "--case-schema", type=Path, default=ROOT / "contracts/v1/case.schema.json"
    )
    parser.add_argument(
        "--gold-schema", type=Path, default=ROOT / "contracts/v1/gold-label.schema.json"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        cases = read_jsonl(args.cases)
        gold = read_jsonl(args.gold)
        selection = json.loads(args.selection.read_text("utf-8"))["task_ids"]
        tasks = {row["task_id"]: row for row in read_jsonl(args.tasks)}
        relevance = json.loads(args.relevance.read_text("utf-8"))
        candidate_ids = read_candidate_ids(args.candidates)
        case_validator = Draft202012Validator(json.loads(args.case_schema.read_text("utf-8")))
        gold_validator = Draft202012Validator(json.loads(args.gold_schema.read_text("utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as error:
        return fail(str(error))

    problems = verify_stage1(
        cases,
        gold,
        selection=selection,
        tasks=tasks,
        relevance=relevance,
        candidate_ids=candidate_ids,
        case_validator=case_validator,
        gold_validator=gold_validator,
    )
    if problems:
        for problem in problems:
            print(f"FAILED: {problem}", file=sys.stderr)
        return 1

    single = sum(1 for record in gold if len(record["core_gt_ids"]) == 1)
    print("Stage 1 case/gold verification passed")
    print(f"cases: {len(cases)} (the fixed selection, any line order)")
    print(f"gold records: {len(gold)}")
    print(f"single-core tasks: {single}")
    print(f"multi-core tasks: {len(gold) - single}")
    print(f"candidate IDs checked: {len(candidate_ids)}")
    print("case_id matches task and condition: yes")
    print("cases and gold identical to records rebuilt from the source: yes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
