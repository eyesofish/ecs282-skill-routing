#!/usr/bin/env python3
"""Create the deterministic 15-dev/60-test split for scored core tasks."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path


SCHEMA_VERSION = "1.0"
EXPECTED_SCORED_TASKS = 75


class SplitError(RuntimeError):
    """Raised when source data or split policy is invalid."""


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SplitError(f"cannot read JSON from {path}: {error}") from error
    if not isinstance(value, dict):
        raise SplitError(f"expected a JSON object in {path}")
    return value


def read_tasks(path: Path) -> dict[str, dict]:
    tasks: dict[str, dict] = {}
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                task_id = record.get("task_id") if isinstance(record, dict) else None
                if not isinstance(task_id, str) or not task_id:
                    raise SplitError(f"missing task_id at {path}:{line_number}")
                if task_id in tasks:
                    raise SplitError(f"duplicate task_id: {task_id}")
                tasks[task_id] = record
    except (OSError, json.JSONDecodeError) as error:
        raise SplitError(f"cannot read tasks from {path}: {error}") from error
    return tasks


def read_candidate_ids(path: Path) -> set[str]:
    identifiers: set[str] = set()
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                skill_id = record.get("skill_id") if isinstance(record, dict) else None
                if not isinstance(skill_id, str) or not skill_id:
                    raise SplitError(f"missing skill_id at {path}:{line_number}")
                if skill_id in identifiers:
                    raise SplitError(f"duplicate skill_id: {skill_id}")
                identifiers.add(skill_id)
    except (OSError, json.JSONDecodeError) as error:
        raise SplitError(f"cannot read candidates from {path}: {error}") from error
    return identifiers


def scored_task_metadata(
    tasks: dict[str, dict], relevance: dict, candidate_ids: set[str]
) -> dict[str, dict[str, str]]:
    metadata: dict[str, dict[str, str]] = {}
    for task_id, labels in relevance.items():
        if not isinstance(labels, dict):
            raise SplitError(f"invalid relevance entry for task {task_id}")
        core_gt_ids = labels.get("core_gt_ids")
        if labels.get("task_type") == "generic_only" or not core_gt_ids:
            continue
        if task_id not in tasks:
            raise SplitError(f"relevance task is missing from tasks.jsonl: {task_id}")
        if not isinstance(core_gt_ids, list) or any(
            not isinstance(skill_id, str) or not skill_id for skill_id in core_gt_ids
        ):
            raise SplitError(f"invalid core_gt_ids for task {task_id}")
        outside_pool = sorted(set(core_gt_ids) - candidate_ids)
        if outside_pool:
            raise SplitError(
                f"core_gt_ids outside Hard pool for task {task_id}: {outside_pool}"
            )
        task_type = labels.get("task_type")
        if task_type not in {"clean", "mixed"}:
            raise SplitError(f"unexpected scored task_type {task_type!r}: {task_id}")
        label_kind = "single" if len(core_gt_ids) == 1 else "multi"
        metadata[task_id] = {
            "task_type": task_type,
            "label_kind": label_kind,
            "stratum": f"{task_type}_{label_kind}",
        }
    if len(metadata) != EXPECTED_SCORED_TASKS:
        raise SplitError(
            f"found {len(metadata)} scored tasks; expected {EXPECTED_SCORED_TASKS}"
        )
    return metadata


def stable_order_key(task_id: str, seed: int) -> tuple[str, str]:
    digest = hashlib.sha256(f"{seed}:{task_id}".encode("utf-8")).hexdigest()
    return digest, task_id


def create_split(
    metadata: dict[str, dict[str, str]],
    mandatory_dev_ids: list[str],
    stratum_targets: dict[str, int],
    seed: int,
) -> tuple[list[str], list[str]]:
    if len(mandatory_dev_ids) != len(set(mandatory_dev_ids)):
        raise SplitError("mandatory dev selection contains duplicate task IDs")
    missing_mandatory = sorted(set(mandatory_dev_ids) - set(metadata))
    if missing_mandatory:
        raise SplitError(f"mandatory dev tasks are not scored: {missing_mandatory}")
    if any(not isinstance(value, int) or value < 0 for value in stratum_targets.values()):
        raise SplitError("stratum targets must be nonnegative integers")

    groups: dict[str, list[str]] = defaultdict(list)
    for task_id, item in metadata.items():
        groups[item["stratum"]].append(task_id)
    mandatory_by_stratum: Counter[str] = Counter(
        metadata[task_id]["stratum"] for task_id in mandatory_dev_ids
    )

    dev_ids = set(mandatory_dev_ids)
    for stratum, target in sorted(stratum_targets.items()):
        group = groups.get(stratum, [])
        mandatory_count = mandatory_by_stratum[stratum]
        if target < mandatory_count:
            raise SplitError(
                f"target {target} for {stratum} is below mandatory count "
                f"{mandatory_count}"
            )
        if target > len(group):
            raise SplitError(
                f"target {target} for {stratum} exceeds available count {len(group)}"
            )
        candidates = sorted(
            (task_id for task_id in group if task_id not in dev_ids),
            key=lambda task_id: stable_order_key(task_id, seed),
        )
        dev_ids.update(candidates[: target - mandatory_count])

    known_strata = set(groups)
    unknown_targets = set(stratum_targets) - known_strata
    missing_targets = known_strata - set(stratum_targets)
    if unknown_targets or missing_targets:
        raise SplitError(
            f"stratum policy mismatch: unknown={sorted(unknown_targets)}, "
            f"missing={sorted(missing_targets)}"
        )

    expected_dev_size = sum(stratum_targets.values())
    if len(dev_ids) != expected_dev_size:
        raise SplitError(f"created {len(dev_ids)} dev tasks; expected {expected_dev_size}")
    test_ids = set(metadata) - dev_ids
    return sorted(dev_ids), sorted(test_ids)


def split_counts(task_ids: list[str], metadata: dict[str, dict[str, str]]) -> dict:
    type_counts = Counter(metadata[task_id]["task_type"] for task_id in task_ids)
    label_counts = Counter(metadata[task_id]["label_kind"] for task_id in task_ids)
    stratum_counts = Counter(metadata[task_id]["stratum"] for task_id in task_ids)
    return {
        "total": len(task_ids),
        "task_type": dict(sorted(type_counts.items())),
        "label_kind": dict(sorted(label_counts.items())),
        "stratum": dict(sorted(stratum_counts.items())),
    }


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temporary, path)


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
        "--policy",
        type=Path,
        default=Path("data/config/dev_test_split_policy.json"),
    )
    parser.add_argument(
        "--output", type=Path, default=Path("data/splits/dev_test_split.json")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        tasks = read_tasks(args.tasks)
        relevance = read_json(args.relevance)
        candidate_ids = read_candidate_ids(args.candidates)
        candidate_metadata = read_json(args.candidate_metadata)
        policy = read_json(args.policy)
        mandatory_path = Path(policy["mandatory_dev_selection"])
        mandatory_selection = read_json(mandatory_path)
        mandatory_ids = mandatory_selection.get("task_ids")
        targets = policy.get("stratum_targets")
        seed = policy.get("seed")
        if not isinstance(mandatory_ids, list) or any(
            not isinstance(task_id, str) for task_id in mandatory_ids
        ):
            raise SplitError("mandatory selection must contain a task_ids list")
        if not isinstance(targets, dict) or not isinstance(seed, int):
            raise SplitError("split policy must define stratum_targets and seed")
        metadata = scored_task_metadata(tasks, relevance, candidate_ids)
        dev_ids, test_ids = create_split(metadata, mandatory_ids, targets, seed)
        if len(dev_ids) != policy.get("dev_size"):
            raise SplitError("generated dev size does not match policy")
        if len(test_ids) != policy.get("test_size"):
            raise SplitError("generated test size does not match policy")
        output = {
            "schema_version": SCHEMA_VERSION,
            "artifact": "scored-core-dev-test-split",
            "dataset": candidate_metadata.get("dataset"),
            "policy": {
                "path": args.policy.as_posix(),
                "seed": seed,
                "selection_method": "mandatory dev tasks plus SHA-256(seed:task_id) within strata",
                "scored_task_rule": policy.get("scored_task_rule"),
                "stratum_targets": targets,
            },
            "mandatory_stage1_dev_task_ids": mandatory_ids,
            "dev_task_ids": dev_ids,
            "test_task_ids": test_ids,
            "counts": {
                "all_scored": split_counts(sorted(metadata), metadata),
                "dev": split_counts(dev_ids, metadata),
                "test": split_counts(test_ids, metadata),
            },
        }
        write_json(args.output, output)
    except (KeyError, SplitError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(f"created deterministic split at {args.output}")
    print(f"dev: {len(dev_ids)} tasks; test: {len(test_ids)} tasks")
    print(
        "dev balance: "
        f"{output['counts']['dev']['label_kind']['single']} single, "
        f"{output['counts']['dev']['label_kind']['multi']} multi, "
        f"{output['counts']['dev']['task_type']['clean']} clean, "
        f"{output['counts']['dev']['task_type']['mixed']} mixed"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
