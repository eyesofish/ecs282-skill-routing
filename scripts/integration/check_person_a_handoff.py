#!/usr/bin/env python3
"""Run every available Person A data/evaluation boundary check in order."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def run(label: str, arguments: list[str]) -> None:
    print(f"\n== {label} ==", flush=True)
    completed = subprocess.run(arguments, cwd=ROOT, check=False)
    if completed.returncode != 0:
        raise SystemExit(
            f"{label} failed with exit code {completed.returncode}: {arguments}"
        )


def main() -> int:
    python = sys.executable
    run(
        "Candidate library",
        [python, "scripts/data/verify_candidate_library.py"],
    )
    run(
        "Cases and separate gold labels",
        [python, "scripts/data/verify_stage1_cases.py"],
    )
    run(
        "Development/test split",
        [python, "scripts/data/verify_dev_test_split.py"],
    )
    run(
        "History-generation configuration",
        [python, "-m", "scripts.data.verify_history_generation_config"],
    )
    run(
        "Stage 2 base artifacts",
        [python, "-m", "scripts.data.verify_stage2_base"],
    )
    run(
        "History-dependent diagnostic requests",
        [python, "-m", "scripts.data.verify_history_dependent_requests"],
    )
    run(
        "Automated tests",
        [python, "-m", "unittest", "discover", "-s", "tests", "-v"],
    )
    run(
        "Evaluator smoke run",
        [
            python,
            "-m",
            "src.evaluation.evaluate_predictions",
            "--cases",
            "data/stage1/dev_cases.jsonl",
            "--gold",
            "data/stage1/dev_gold.jsonl",
            "--predictions",
            "examples/stage1_smoke_predictions.jsonl",
            "--candidates",
            "data/processed/candidates.jsonl",
            "--output",
            "data/stage1/reports/smoke_report.json",
        ],
    )
    print("\nPerson A Stage 1 handoff is locally ready.")
    print("Real BM25 + Go runner integration is still required from Persons B and C.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
