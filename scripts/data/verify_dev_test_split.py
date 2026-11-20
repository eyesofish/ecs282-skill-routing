#!/usr/bin/env python3
"""Recompute and verify the tracked dev/test split against pinned source data."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from create_dev_test_split import (  # pylint: disable=import-error
    SplitError,
    create_split,
    read_candidate_ids,
    read_json,
    read_tasks,
    scored_task_metadata,
    split_counts,
)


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
        "--policy", type=Path, default=Path("data/config/dev_test_split_policy.json")
    )
    parser.add_argument(
        "--split", type=Path, default=Path("data/splits/dev_test_split.json")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        tasks = read_tasks(args.tasks)
        relevance = read_json(args.relevance)
        candidate_ids = read_candidate_ids(args.candidates)
        policy = read_json(args.policy)
        split = read_json(args.split)
        mandatory = read_json(Path(policy["mandatory_dev_selection"]))["task_ids"]
        metadata = scored_task_metadata(tasks, relevance, candidate_ids)
        expected_dev, expected_test = create_split(
            metadata, mandatory, policy["stratum_targets"], policy["seed"]
        )
    except (KeyError, SplitError) as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1

    errors: list[str] = []
    actual_dev = split.get("dev_task_ids")
    actual_test = split.get("test_task_ids")
    if actual_dev != expected_dev:
        errors.append("dev_task_ids do not match deterministic recomputation")
    if actual_test != expected_test:
        errors.append("test_task_ids do not match deterministic recomputation")
    if set(actual_dev or []) & set(actual_test or []):
        errors.append("dev and test overlap")
    if set(actual_dev or []) | set(actual_test or []) != set(metadata):
        errors.append("dev/test union does not equal all scored tasks")
    if not set(mandatory).issubset(set(actual_dev or [])):
        errors.append("a mandatory Stage 1 task is outside dev")
    expected_counts = {
        "all_scored": split_counts(sorted(metadata), metadata),
        "dev": split_counts(expected_dev, metadata),
        "test": split_counts(expected_test, metadata),
    }
    if split.get("counts") != expected_counts:
        errors.append("stored counts do not match source data")

    if errors:
        for error in errors:
            print(f"FAILED: {error}", file=sys.stderr)
        return 1

    print("dev/test split verification passed")
    print(f"scored tasks: {len(metadata)}")
    print(f"dev tasks: {len(expected_dev)}")
    print(f"test tasks: {len(expected_test)}")
    print(
        "dev balance: "
        f"{expected_counts['dev']['label_kind']['single']} single, "
        f"{expected_counts['dev']['label_kind']['multi']} multi, "
        f"{expected_counts['dev']['task_type']['clean']} clean, "
        f"{expected_counts['dev']['task_type']['mixed']} mixed"
    )
    print("overlap: 0")
    print("mandatory Stage 1 tasks in dev: yes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
