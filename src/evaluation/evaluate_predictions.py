#!/usr/bin/env python3
"""Strictly validate and score one retrieval run keyed by case_id."""

from __future__ import annotations

import argparse
import json
import math
import sys
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from jsonschema import Draft202012Validator

from src.evaluation.case_ids import case_id_problem
from src.evaluation.metrics import METRIC_NAMES, compute_metrics, zero_metrics


SCHEMA_VERSION = "1.0"
CONTRACTS = Path(__file__).resolve().parents[2] / "contracts" / "v1"


class EvaluationInputError(RuntimeError):
    """Raised when trusted cases, labels, or candidates are invalid."""


@lru_cache(maxsize=None)
def validator(name: str) -> Draft202012Validator:
    """Validator for one public v1 contract, so the evaluator applies the same rules."""
    schema = json.loads((CONTRACTS / f"{name}.schema.json").read_text("utf-8"))
    return Draft202012Validator(schema)


def schema_problem(name: str, record: dict) -> str | None:
    errors = sorted(validator(name).iter_errors(record), key=lambda error: list(error.path))
    if not errors:
        return None
    error = errors[0]
    where = "/".join(str(part) for part in error.path) or "record"
    return f"breaks {name} schema at {where}: {error.message}"


def reject_constant(value: str) -> float:
    raise ValueError(f"non-finite number {value} is not valid JSON")


def read_jsonl(path: Path) -> Iterable[tuple[int, dict]]:
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    raise EvaluationInputError(f"blank line at {path}:{line_number}")
                try:
                    value = json.loads(line, parse_constant=reject_constant)
                except ValueError as error:
                    raise EvaluationInputError(
                        f"invalid JSON at {path}:{line_number}: {error}"
                    ) from error
                if not isinstance(value, dict):
                    raise EvaluationInputError(
                        f"expected object at {path}:{line_number}"
                    )
                yield line_number, value
    except OSError as error:
        raise EvaluationInputError(f"cannot read {path}: {error}") from error


def keyed_records(path: Path, key: str) -> dict[str, dict]:
    records: dict[str, dict] = {}
    for line_number, record in read_jsonl(path):
        value = record.get(key)
        if not isinstance(value, str) or not value:
            raise EvaluationInputError(f"missing {key} at {path}:{line_number}")
        if value in records:
            raise EvaluationInputError(f"duplicate {key} {value!r} in {path}")
        records[value] = record
    return records


def candidate_ids(path: Path) -> set[str]:
    identifiers: set[str] = set()
    for line_number, record in read_jsonl(path):
        skill_id = record.get("skill_id")
        if not isinstance(skill_id, str) or not skill_id:
            raise EvaluationInputError(
                f"missing skill_id at {path}:{line_number}"
            )
        if skill_id in identifiers:
            raise EvaluationInputError(
                f"duplicate skill_id {skill_id!r} in {path}"
            )
        identifiers.add(skill_id)
    return identifiers


def validate_cases_and_gold(
    cases: dict[str, dict], gold: dict[str, dict], pool_ids: set[str]
) -> None:
    if not cases:
        raise EvaluationInputError("case file is empty")
    for task_id, label in gold.items():
        problem = schema_problem("gold-label", label)
        if problem:
            raise EvaluationInputError(f"gold record for task {task_id} {problem}")
        if label["task_id"] != task_id:
            raise EvaluationInputError(f"gold record keyed as {task_id} names another task")
        if any(not math.isfinite(value) for value in label["relevance"].values()):
            raise EvaluationInputError(f"non-finite relevance for task {task_id}")
        outside_pool = (set(label["core_gt_ids"]) | set(label["relevance"])) - pool_ids
        if outside_pool:
            raise EvaluationInputError(
                f"gold IDs outside candidate pool for task {task_id}: "
                f"{sorted(outside_pool)}"
            )
    for case_id, case in cases.items():
        problem = schema_problem("case", case)
        if problem:
            raise EvaluationInputError(f"case {case_id} {problem}")
        problem = case_id_problem(case)
        if problem:
            raise EvaluationInputError(problem)
        if case["task_id"] not in gold:
            raise EvaluationInputError(f"case {case_id} has no gold record")


def prediction_problem(prediction: dict, pool_ids: set[str]) -> str | None:
    problem = schema_problem("prediction", prediction)
    if problem:
        return problem
    ranked_ids = prediction["ranked_skill_ids"]
    unknown = sorted(set(ranked_ids) - pool_ids)
    if unknown:
        return f"ranked_skill_ids contains unknown IDs: {unknown[:5]}"
    return None


def mean_metrics(per_case_metrics: list[dict[str, float]]) -> dict[str, float]:
    if not per_case_metrics:
        return zero_metrics()
    return {
        name: sum(metrics[name] for metrics in per_case_metrics)
        / len(per_case_metrics)
        for name in METRIC_NAMES
    }


def evaluate_run(
    cases: dict[str, dict],
    gold: dict[str, dict],
    predictions: list[dict],
    pool_ids: set[str],
    *,
    incomplete_policy: str = "error",
) -> dict:
    if incomplete_policy not in {"error", "zero"}:
        raise ValueError("incomplete_policy must be 'error' or 'zero'")
    validate_cases_and_gold(cases, gold, pool_ids)

    prediction_by_case: dict[str, dict] = {}
    global_errors: list[str] = []
    duplicate_case_ids: set[str] = set()
    for index, prediction in enumerate(predictions, start=1):
        case_id = prediction.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            global_errors.append(f"prediction {index} has no valid case_id")
            continue
        if case_id in prediction_by_case:
            duplicate_case_ids.add(case_id)
            global_errors.append(f"duplicate prediction for case_id {case_id}")
            continue
        prediction_by_case[case_id] = prediction

    expected_ids = set(cases)
    unexpected_ids = sorted(set(prediction_by_case) - expected_ids)
    for case_id in unexpected_ids:
        global_errors.append(f"unexpected prediction for case_id {case_id}")

    # Only schema-valid predictions name a run; an aggregate must belong to
    # exactly one (run_id, strategy, method) configuration.
    run_configs = {
        (prediction["run_id"], prediction["strategy"], prediction["method"])
        for prediction in predictions
        if schema_problem("prediction", prediction) is None
    }
    if len(run_configs) > 1:
        global_errors.append(
            "prediction file contains multiple run configurations: "
            + ", ".join(sorted("/".join(config) for config in run_configs))
        )
    elif not run_configs:
        global_errors.append("no valid prediction names a run configuration")

    per_case: list[dict] = []
    metrics_for_aggregate: list[dict[str, float]] = []
    status_counts = {"success": 0, "error": 0, "missing": 0, "invalid": 0}

    for case_id, case in cases.items():
        task_id = case["task_id"]
        prediction = prediction_by_case.get(case_id)
        entry = {"case_id": case_id, "task_id": task_id}
        metrics: dict[str, float] | None = None

        if prediction is None:
            entry.update({"status": "missing", "error": "prediction is missing"})
            status_counts["missing"] += 1
        elif case_id in duplicate_case_ids:
            entry.update({"status": "invalid", "error": "duplicate prediction"})
            status_counts["invalid"] += 1
        else:
            problem = prediction_problem(prediction, pool_ids)
            if problem:
                entry.update({"status": "invalid", "error": problem})
                status_counts["invalid"] += 1
            elif prediction["status"] == "error":
                entry.update({"status": "error", "error": prediction["error"]})
                status_counts["error"] += 1
            else:
                label = gold[task_id]
                metrics = compute_metrics(
                    prediction["ranked_skill_ids"],
                    set(label["core_gt_ids"]),
                    label["relevance"],
                )
                entry.update(
                    {
                        "status": "success",
                        "returned_count": len(prediction["ranked_skill_ids"]),
                        "metrics": metrics,
                    }
                )
                status_counts["success"] += 1

        if metrics is not None:
            metrics_for_aggregate.append(metrics)
        elif incomplete_policy == "zero":
            metrics = zero_metrics()
            entry["metrics"] = metrics
            metrics_for_aggregate.append(metrics)
        per_case.append(entry)

    incomplete_count = (
        status_counts["error"]
        + status_counts["missing"]
        + status_counts["invalid"]
    )
    complete = incomplete_count == 0 and not global_errors
    aggregate = None
    if len(run_configs) == 1 and (complete or incomplete_policy == "zero"):
        aggregate = mean_metrics(metrics_for_aggregate)

    run = None
    if len(run_configs) == 1:
        run_id, strategy, method = next(iter(run_configs))
        run = {"run_id": run_id, "strategy": strategy, "method": method}

    return {
        "schema_version": SCHEMA_VERSION,
        "complete": complete,
        "incomplete_policy": incomplete_policy,
        "run": run,
        "counts": {
            "expected": len(cases),
            "predictions_received": len(predictions),
            **status_counts,
            "unexpected": len(unexpected_ids),
        },
        "aggregate": aggregate,
        "per_case": per_case,
        "validation_errors": global_errors,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--gold", type=Path, required=True)
    parser.add_argument("--predictions", type=Path, required=True)
    parser.add_argument("--candidates", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--incomplete-policy", choices=("error", "zero"), default="error"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        cases = keyed_records(args.cases, "case_id")
        gold = keyed_records(args.gold, "task_id")
        pool_ids = candidate_ids(args.candidates)
        predictions = [record for _, record in read_jsonl(args.predictions)]
        report = evaluate_run(
            cases,
            gold,
            predictions,
            pool_ids,
            incomplete_policy=args.incomplete_policy,
        )
    except EvaluationInputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    try:
        text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    except ValueError as error:
        print(f"error: report contains a non-finite number: {error}", file=sys.stderr)
        return 2
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
        print(f"evaluation report: {args.output}")
        print(json.dumps({"complete": report["complete"], **report["counts"]}))
    else:
        print(text)
    return 0 if report["complete"] or report["aggregate"] is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
