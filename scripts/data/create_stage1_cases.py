#!/usr/bin/env python3
"""Create answer-free Stage 1 dev cases and a separate core gold file."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path


SCHEMA_VERSION = "1.0"


class CasePreparationError(RuntimeError):
    """Raised when source data cannot produce valid Stage 1 cases."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise CasePreparationError(f"cannot read JSON from {path}: {error}") from error
    if not isinstance(value, dict):
        raise CasePreparationError(f"expected a JSON object in {path}")
    return value


def read_tasks(path: Path) -> dict[str, dict]:
    tasks: dict[str, dict] = {}
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    raise CasePreparationError(
                        f"expected a task object at {path}:{line_number}"
                    )
                task_id = record.get("task_id")
                if not isinstance(task_id, str) or not task_id:
                    raise CasePreparationError(
                        f"missing task_id at {path}:{line_number}"
                    )
                if task_id in tasks:
                    raise CasePreparationError(f"duplicate task_id: {task_id}")
                tasks[task_id] = record
    except (OSError, json.JSONDecodeError) as error:
        raise CasePreparationError(f"cannot read tasks from {path}: {error}") from error
    return tasks


def read_candidate_ids(path: Path) -> set[str]:
    candidate_ids: set[str] = set()
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                skill_id = record.get("skill_id") if isinstance(record, dict) else None
                if not isinstance(skill_id, str) or not skill_id:
                    raise CasePreparationError(
                        f"missing skill_id at {path}:{line_number}"
                    )
                if skill_id in candidate_ids:
                    raise CasePreparationError(f"duplicate candidate ID: {skill_id}")
                candidate_ids.add(skill_id)
    except (OSError, json.JSONDecodeError) as error:
        raise CasePreparationError(
            f"cannot read candidate IDs from {path}: {error}"
        ) from error
    return candidate_ids


def write_jsonl(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            stream.write("\n")
    os.replace(temporary, path)


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temporary, path)


def create_records(
    selected_task_ids: list[str],
    tasks: dict[str, dict],
    relevance: dict,
    candidate_ids: set[str],
    *,
    split: str = "dev",
    minimum_tasks: int = 3,
    maximum_tasks: int = 5,
) -> tuple[list[dict], list[dict], list[dict]]:
    if not minimum_tasks <= len(selected_task_ids) <= maximum_tasks:
        raise CasePreparationError(
            f"selection must contain {minimum_tasks}-{maximum_tasks} tasks"
        )
    if split not in {"dev", "test"}:
        raise CasePreparationError(f"unsupported split: {split}")
    if len(selected_task_ids) != len(set(selected_task_ids)):
        raise CasePreparationError("Stage 1 selection contains duplicate task IDs")

    cases: list[dict] = []
    gold_records: list[dict] = []
    selection_details: list[dict] = []

    for task_id in selected_task_ids:
        task = tasks.get(task_id)
        labels = relevance.get(task_id)
        if task is None:
            raise CasePreparationError(f"selected task does not exist: {task_id}")
        if not isinstance(labels, dict):
            raise CasePreparationError(f"selected task has no labels: {task_id}")
        if labels.get("task_type") == "generic_only":
            raise CasePreparationError(f"generic_only task cannot be scored: {task_id}")

        current_request = task.get("instruction_text")
        if not isinstance(current_request, str) or not current_request.strip():
            raise CasePreparationError(f"task has no complete request: {task_id}")

        core_gt_ids = labels.get("core_gt_ids")
        if not isinstance(core_gt_ids, list) or not core_gt_ids:
            raise CasePreparationError(f"task has no core_gt_ids: {task_id}")
        if any(not isinstance(skill_id, str) or not skill_id for skill_id in core_gt_ids):
            raise CasePreparationError(f"invalid core_gt_ids for task: {task_id}")
        if len(core_gt_ids) != len(set(core_gt_ids)):
            raise CasePreparationError(f"duplicate core_gt_ids for task: {task_id}")

        source_relevance = labels.get("relevance")
        if not isinstance(source_relevance, dict) or not source_relevance:
            raise CasePreparationError(f"task has no graded relevance: {task_id}")
        if any(
            not isinstance(skill_id, str)
            or not skill_id
            or not isinstance(grade, (int, float))
            or isinstance(grade, bool)
            or grade < 0
            for skill_id, grade in source_relevance.items()
        ):
            raise CasePreparationError(f"invalid graded relevance for task: {task_id}")

        missing_core_ids = sorted(set(core_gt_ids) - candidate_ids)
        if missing_core_ids:
            raise CasePreparationError(
                f"task {task_id} has core_gt_ids outside the Hard pool: "
                f"{missing_core_ids}"
            )
        # The benchmark contains relevance labels for skills that do not appear in
        # every tier. Match the official evaluator by restricting graded relevance
        # to IDs in the active Hard candidate pool.
        graded_relevance = {
            skill_id: grade
            for skill_id, grade in source_relevance.items()
            if skill_id in candidate_ids
        }
        if not graded_relevance:
            raise CasePreparationError(
                f"task has no graded relevance inside the Hard pool: {task_id}"
            )

        case_id = f"{task_id}__no-history__v1"
        cases.append(
            {
                "schema_version": SCHEMA_VERSION,
                "case_id": case_id,
                "task_id": task_id,
                "split": split,
                "condition_id": "no-history",
                "current_request": current_request,
                "history": [],
            }
        )
        gold_records.append(
            {
                "schema_version": SCHEMA_VERSION,
                "task_id": task_id,
                "core_gt_ids": core_gt_ids,
                "relevance": graded_relevance,
            }
        )
        selection_details.append(
            {
                "task_id": task_id,
                "task_type": labels.get("task_type"),
                "core_gt_count": len(core_gt_ids),
                "source_relevance_count": len(source_relevance),
                "graded_relevance_count": len(graded_relevance),
            }
        )

    return cases, gold_records, selection_details


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--tasks", type=Path, default=Path("data/raw/eval_core/tasks.jsonl")
    )
    parser.add_argument(
        "--relevance", type=Path, default=Path("data/raw/eval_core/relevance.json")
    )
    parser.add_argument(
        "--candidates",
        type=Path,
        default=Path("data/processed/candidates.jsonl"),
    )
    parser.add_argument(
        "--candidate-metadata",
        type=Path,
        default=Path("data/manifests/eval_core_hard.json"),
    )
    parser.add_argument(
        "--selection",
        type=Path,
        default=Path("data/config/stage1_dev_selection.json"),
    )
    parser.add_argument(
        "--cases", type=Path, default=Path("data/stage1/dev_cases.jsonl")
    )
    parser.add_argument(
        "--gold", type=Path, default=Path("data/stage1/dev_gold.jsonl")
    )
    parser.add_argument(
        "--manifest", type=Path, default=Path("data/stage1/manifest.json")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        selection = read_json(args.selection)
        task_ids = selection.get("task_ids")
        if not isinstance(task_ids, list) or any(
            not isinstance(task_id, str) for task_id in task_ids
        ):
            raise CasePreparationError("selection must contain a task_ids string list")
        tasks = read_tasks(args.tasks)
        relevance = read_json(args.relevance)
        candidate_ids = read_candidate_ids(args.candidates)
        candidate_metadata = read_json(args.candidate_metadata)
        cases, gold_records, details = create_records(
            task_ids, tasks, relevance, candidate_ids
        )
        write_jsonl(args.cases, cases)
        write_jsonl(args.gold, gold_records)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "artifact": "stage1-dev-cases-and-gold",
            "dataset": candidate_metadata.get("dataset"),
            "contracts": {
                "cases": "contracts/v1/case.schema.json",
                "gold": "contracts/v1/gold-label.schema.json",
            },
            "selection": args.selection.as_posix(),
            "case_count": len(cases),
            "gold_count": len(gold_records),
            "selected_tasks": details,
            "outputs": {
                "cases": {
                    "path": args.cases.as_posix(),
                    "bytes": args.cases.stat().st_size,
                    "sha256": sha256_file(args.cases),
                },
                "gold": {
                    "path": args.gold.as_posix(),
                    "bytes": args.gold.stat().st_size,
                    "sha256": sha256_file(args.gold),
                },
            },
        }
        write_json(args.manifest, manifest)
    except CasePreparationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    single_count = sum(item["core_gt_count"] == 1 for item in details)
    print(f"created {len(cases)} no-history dev cases at {args.cases}")
    print(f"created {len(gold_records)} separate gold records at {args.gold}")
    print(f"core-label mix: {single_count} single, {len(details) - single_count} multi")
    print(f"manifest: {args.manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
