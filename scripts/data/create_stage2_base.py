#!/usr/bin/env python3
"""Create 60 test no-history cases, separate gold, and unrelated donors."""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

from scripts.data.create_stage1_cases import (
    CasePreparationError,
    create_records,
    read_candidate_ids,
    read_json,
    read_tasks,
    sha256_file,
    write_json,
    write_jsonl,
)


WORD_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")
STOPWORDS = {
    "and", "are", "but", "can", "create", "data", "file", "for", "from",
    "have", "into", "must", "not", "output", "result", "should", "task",
    "that", "the", "their", "then", "this", "use", "using", "will", "with",
    "write", "you", "your",
}


def lexical_terms(text: str) -> set[str]:
    """Return simple content terms used only for deterministic donor pairing."""
    return {
        word.lower()
        for word in WORD_PATTERN.findall(text)
        if word.lower() not in STOPWORDS
    }


def jaccard(left: set[str], right: set[str]) -> float:
    """Return Jaccard similarity, treating two empty sets as identical."""
    union = left | right
    return len(left & right) / len(union) if union else 1.0


def donor_tie_break(seed: int, target_id: str, donor_id: str) -> str:
    return hashlib.sha256(f"{seed}:{target_id}:{donor_id}".encode()).hexdigest()


def create_donor_map(
    task_ids: list[str], tasks: dict[str, dict], seed: int
) -> list[dict]:
    """Pair each target with the least lexically similar test task."""
    terms = {
        task_id: lexical_terms(tasks[task_id]["instruction_text"])
        for task_id in task_ids
    }
    donors: list[dict] = []
    for target_id in sorted(task_ids):
        candidates = []
        for donor_id in task_ids:
            if donor_id == target_id:
                continue
            similarity = jaccard(terms[target_id], terms[donor_id])
            candidates.append(
                (similarity, donor_tie_break(seed, target_id, donor_id), donor_id)
            )
        similarity, _, donor_id = min(candidates)
        donors.append(
            {
                "target_task_id": target_id,
                "donor_task_id": donor_id,
                "lexical_jaccard": round(similarity, 8),
            }
        )
    return donors


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split-name", choices=("dev", "test"), default="test")
    parser.add_argument("--tasks", type=Path, default=Path("data/raw/eval_core/tasks.jsonl"))
    parser.add_argument(
        "--relevance", type=Path, default=Path("data/raw/eval_core/relevance.json")
    )
    parser.add_argument(
        "--candidates", type=Path, default=Path("data/processed/candidates.jsonl")
    )
    parser.add_argument(
        "--candidate-metadata",
        type=Path,
        default=Path("data/manifests/eval_core_hard.json"),
    )
    parser.add_argument(
        "--split", type=Path, default=Path("data/splits/dev_test_split.json")
    )
    parser.add_argument(
        "--history-config",
        type=Path,
        default=Path("data/config/history_generation_v1.json"),
    )
    parser.add_argument(
        "--cases", type=Path, default=Path("data/stage2/test_no_history_cases.jsonl")
    )
    parser.add_argument(
        "--gold", type=Path, default=Path("data/stage2/test_gold.jsonl")
    )
    parser.add_argument(
        "--donors", type=Path, default=Path("data/stage2/unrelated_donors.json")
    )
    parser.add_argument(
        "--manifest", type=Path, default=Path("data/stage2/base_manifest.json")
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        split = read_json(args.split)
        config = read_json(args.history_config)
        tasks = read_tasks(args.tasks)
        relevance = read_json(args.relevance)
        candidate_ids = read_candidate_ids(args.candidates)
        candidate_metadata = read_json(args.candidate_metadata)
        expected_tasks = 15 if args.split_name == "dev" else 60
        task_ids = split.get(f"{args.split_name}_task_ids")
        if not isinstance(task_ids, list) or len(task_ids) != expected_tasks:
            raise CasePreparationError(
                f"split must contain exactly {expected_tasks} {args.split_name} task IDs"
            )
        cases, gold, details = create_records(
            task_ids,
            tasks,
            relevance,
            candidate_ids,
            split=args.split_name,
            minimum_tasks=expected_tasks,
            maximum_tasks=expected_tasks,
        )
        seed = config["implementation_decisions"]["seed"]
        donors = create_donor_map(task_ids, tasks, seed)
        write_jsonl(args.cases, cases)
        write_jsonl(args.gold, gold)
        write_json(
            args.donors,
            {
                "schema_version": "1.0",
                "method": "minimum lexical Jaccard; SHA-256 seeded tie-break",
                "seed": seed,
                "pairs": donors,
            },
        )
        manifest = {
            "schema_version": "1.0",
            "artifact": f"stage2-{args.split_name}-base",
            "dataset": candidate_metadata.get("dataset"),
            "split": args.split.as_posix(),
            "history_config": args.history_config.as_posix(),
            "counts": {"tasks": len(task_ids), "no_history_cases": len(cases)},
            "selected_tasks": details,
            "outputs": {},
        }
        for name, path in (("cases", args.cases), ("gold", args.gold), ("donors", args.donors)):
            manifest["outputs"][name] = {
                "path": path.as_posix(),
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
        write_json(args.manifest, manifest)
    except (KeyError, CasePreparationError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"created {len(cases)} {args.split_name} no-history cases at {args.cases}")
    print(f"created {len(gold)} separate gold records at {args.gold}")
    print(f"created {len(donors)} fixed unrelated donor pairs at {args.donors}")
    print(f"manifest: {args.manifest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
