#!/usr/bin/env python3
"""Verify tracked Stage 2 dev/test base cases, gold labels, and donors."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator

from scripts.data.create_fact_cards import FactCardError, validate_fact_cards
from scripts.data.create_stage1_cases import (
    CasePreparationError,
    create_records,
    read_candidate_ids,
    read_json,
    read_tasks,
)
from src.evaluation.case_ids import case_id_problem


ROOT = Path(__file__).resolve().parents[2]


def read_jsonl(path: Path) -> list[dict]:
    records: list[dict] = []
    with path.open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError(f"expected object at {path}:{line_number}")
            records.append(value)
    return records


def verify_one(
    split_name: str,
    expected: int,
    tasks: dict[str, dict],
    relevance: dict,
    candidate_ids: set[str],
) -> None:
    case_path = ROOT / f"data/stage2/{split_name}_no_history_cases.jsonl"
    gold_path = ROOT / f"data/stage2/{split_name}_gold.jsonl"
    donor_name = "unrelated_donors.json" if split_name == "test" else "dev_unrelated_donors.json"
    donor_path = ROOT / "data/stage2" / donor_name
    split = read_json(ROOT / "data/splits/dev_test_split.json")
    expected_ids = set(split[f"{split_name}_task_ids"])
    cases = read_jsonl(case_path)
    gold = read_jsonl(gold_path)
    donors = read_json(donor_path)
    case_schema = read_json(ROOT / "contracts/v1/case.schema.json")
    gold_schema = read_json(ROOT / "contracts/v1/gold-label.schema.json")
    case_validator = Draft202012Validator(case_schema)
    gold_validator = Draft202012Validator(gold_schema)

    if len(cases) != expected or len(gold) != expected:
        raise ValueError(f"{split_name} must contain {expected} cases and gold records")
    case_ids: set[str] = set()
    task_ids: set[str] = set()
    for case in cases:
        case_validator.validate(case)
        problem = case_id_problem(case)
        if problem:
            raise ValueError(problem)
        task_id = case["task_id"]
        if task_id in task_ids or case["case_id"] in case_ids:
            raise ValueError(f"duplicate {split_name} base case: {task_id}")
        if case["split"] != split_name or case["condition_id"] != "no-history":
            raise ValueError(f"invalid base condition for {task_id}")
        if case["history"] != []:
            raise ValueError(f"base history is not empty for {task_id}")
        if case["current_request"] != tasks[task_id]["instruction_text"]:
            raise ValueError(f"request differs from source for {task_id}")
        task_ids.add(task_id)
        case_ids.add(case["case_id"])
    if task_ids != expected_ids:
        raise ValueError(f"{split_name} base tasks do not match the fixed split")

    gold_ids: set[str] = set()
    for record in gold:
        gold_validator.validate(record)
        gold_ids.add(record["task_id"])
    if gold_ids != expected_ids or len(gold_ids) != len(gold):
        raise ValueError(f"{split_name} gold IDs do not match the fixed split")

    # Rebuild cases and gold from the pinned source with the producing code;
    # the files must match exactly (line order aside). This catches labels
    # copied from another task, which the schema alone cannot.
    rebuilt_cases, rebuilt_gold, _ = create_records(
        split[f"{split_name}_task_ids"], tasks, relevance, candidate_ids,
        split=split_name, minimum_tasks=expected, maximum_tasks=expected,
    )
    cases_by_task = {case["task_id"]: case for case in cases}
    gold_by_task = {record["task_id"]: record for record in gold}
    for record in rebuilt_cases:
        if cases_by_task[record["task_id"]] != record:
            raise ValueError(f"{split_name} case for {record['task_id']} differs from the source")
    for record in rebuilt_gold:
        if gold_by_task[record["task_id"]] != record:
            raise ValueError(
                f"{split_name} gold for {record['task_id']} differs from the source labels"
            )

    pairs = donors.get("pairs")
    if not isinstance(pairs, list) or len(pairs) != expected:
        raise ValueError(f"{split_name} donor map must contain {expected} pairs")
    donor_targets: set[str] = set()
    for pair in pairs:
        target = pair.get("target_task_id")
        donor = pair.get("donor_task_id")
        if target in donor_targets or target not in expected_ids:
            raise ValueError(f"invalid donor target: {target}")
        if donor not in expected_ids or donor == target:
            raise ValueError(f"invalid donor for {target}: {donor}")
        donor_targets.add(target)
    if donor_targets != expected_ids:
        raise ValueError(f"{split_name} donor targets do not cover the split")

    # Fact cards: one per task, every fact copied from that task's request only.
    fact_cards = read_jsonl(ROOT / f"data/stage2/{split_name}_fact_cards.jsonl")
    validate_fact_cards(fact_cards, cases)
    if len(fact_cards) != expected:
        raise ValueError(f"{split_name} must contain {expected} fact cards")


def main() -> int:
    try:
        tasks = read_tasks(ROOT / "data/raw/eval_core/tasks.jsonl")
        relevance = read_json(ROOT / "data/raw/eval_core/relevance.json")
        candidate_ids = read_candidate_ids(ROOT / "data/processed/candidates.jsonl")
        verify_one("dev", 15, tasks, relevance, candidate_ids)
        verify_one("test", 60, tasks, relevance, candidate_ids)
    except (
        OSError,
        KeyError,
        ValueError,
        json.JSONDecodeError,
        CasePreparationError,
        FactCardError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("Stage 2 base verification passed")
    print("dev: 15 no-history cases, 15 gold records, 15 donor pairs, 15 fact cards")
    print("test: 60 no-history cases, 60 gold records, 60 donor pairs, 60 fact cards")
    print("every fact is copied from its own request: yes")
    print("requests identical to pinned source: yes")
    print("case_id matches task and condition: yes")
    print("cases and gold identical to records rebuilt from the source: yes")
    print("gold labels separate from model inputs: yes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
