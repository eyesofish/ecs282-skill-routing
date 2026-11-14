#!/usr/bin/env python3
"""Strictly validate and score one retrieval run keyed by case_id."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Iterable

from src.evaluation.metrics import METRIC_NAMES, compute_metrics, zero_metrics


SCHEMA_VERSION = "1.0"
ALLOWED_STRATEGIES = {"query_only", "fixed_window", "query_rewriting"}
ALLOWED_METHODS = {"bm25", "e5", "rrf"}


class EvaluationInputError(RuntimeError):
    """Raised when trusted cases, labels, or candidates are invalid."""


def read_jsonl(path: Path) -> Iterable[tuple[int, dict]]:
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    raise EvaluationInputError(f"blank line at {path}:{line_number}")
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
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
    for case_id, case in cases.items():
        if case.get("schema_version") != SCHEMA_VERSION:
            raise EvaluationInputError(f"unsupported schema_version for case {case_id}")
        task_id = case.get("task_id")
        if not isinstance(task_id, str) or not task_id:
            raise EvaluationInputError(f"case {case_id} has no task_id")
        label = gold.get(task_id)
        if label is None:
            raise EvaluationInputError(f"case {case_id} has no gold record")
        if label.get("schema_version") != SCHEMA_VERSION:
            raise EvaluationInputError(
                f"unsupported schema_version for gold task {task_id}"
            )
        core_gt_ids = label.get("core_gt_ids")
        relevance = label.get("relevance")
        if (
            not isinstance(core_gt_ids, list)
            or not core_gt_ids
            or len(core_gt_ids) != len(set(core_gt_ids))
            or any(not isinstance(value, str) or not value for value in core_gt_ids)
        ):
            raise EvaluationInputError(f"invalid core_gt_ids for task {task_id}")
        if not isinstance(relevance, dict) or not relevance:
            raise EvaluationInputError(f"invalid relevance for task {task_id}")
        invalid_relevance = any(
            not isinstance(skill_id, str)
            or not skill_id
            or not isinstance(value, (int, float))
            or isinstance(value, bool)
            or value < 0
            for skill_id, value in relevance.items()
        )
        if invalid_relevance:
            raise EvaluationInputError(f"invalid relevance for task {task_id}")
        outside_pool = (set(core_gt_ids) | set(relevance)) - pool_ids
        if outside_pool:
            raise EvaluationInputError(
                f"gold IDs outside candidate pool for task {task_id}: "
                f"{sorted(outside_pool)}"
            )


def prediction_problem(prediction: dict, pool_ids: set[str]) -> str | None:
    if prediction.get("schema_version") != SCHEMA_VERSION:
        return "unsupported schema_version"
    required_strings = ("run_id", "case_id", "strategy", "method", "status")
    for field in required_strings:
        if not isinstance(prediction.get(field), str) or not prediction[field]:
            return f"missing or invalid {field}"
    if prediction["strategy"] not in ALLOWED_STRATEGIES:
        return f"unsupported strategy {prediction['strategy']!r}"
    if prediction["method"] not in ALLOWED_METHODS:
        return f"unsupported method {prediction['method']!r}"
    if prediction["status"] not in {"success", "error"}:
        return f"unsupported status {prediction['status']!r}"
    ranked_ids = prediction.get("ranked_skill_ids")
    if not isinstance(ranked_ids, list) or any(
        not isinstance(skill_id, str) or not skill_id for skill_id in ranked_ids
    ):
        return "ranked_skill_ids must be a list of nonempty strings"
    if len(ranked_ids) != len(set(ranked_ids)):
        return "ranked_skill_ids contains duplicates"
    unknown = sorted(set(ranked_ids) - pool_ids)
    if unknown:
        return f"ranked_skill_ids contains unknown IDs: {unknown[:5]}"
    if prediction["status"] == "success" and not ranked_ids:
        return "successful prediction has no ranked_skill_ids"
    if prediction["status"] == "error":
        if ranked_ids:
            return "error prediction must have an empty ranking"
        if not isinstance(prediction.get("error"), str) or not prediction["error"]:
            return "error prediction must include an error message"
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

    run_configs = {
        (
            prediction.get("run_id"),
            prediction.get("strategy"),
            prediction.get("method"),
        )
        for case_id, prediction in prediction_by_case.items()
        if case_id in expected_ids
    }
    if len(run_configs) > 1:
        global_errors.append("prediction file contains multiple run configurations")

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
    if complete or incomplete_policy == "zero":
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

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")
        print(f"evaluation report: {args.output}")
        print(json.dumps({"complete": report["complete"], **report["counts"]}))
    else:
        print(text)
    return 0 if report["complete"] or args.incomplete_policy == "zero" else 1


if __name__ == "__main__":
    raise SystemExit(main())
