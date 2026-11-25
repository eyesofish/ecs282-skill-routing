#!/usr/bin/env python3
"""Combine evaluator reports into the comparisons planned in the proposal.

Input: one evaluator report per (strategy, method) run, all scored on the same
case file. Output: summary tables and paired, task-level differences:

- every history condition against the No History case of the same task
  (proposal 5.1);
- Related against Unrelated history of the same length;
- Query Rewriting, Fixed Window, and Query Only against each other on the same
  case and retrieval method (RQ2);
- everything split into single- and multi-label tasks.

Differences are paired by task. Confidence intervals are percentile bootstrap
intervals over tasks with a fixed seed, so the output is reproducible. Gold
labels are used only to count the relevant skills of each task.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
from pathlib import Path

from src.evaluation.metrics import METRIC_NAMES


SCHEMA_VERSION = "1.0"
NO_HISTORY = "no-history"
ALL_HISTORY = "all-history"
# History-dependent case files prefix every condition, e.g.
# "dependent-no-history" (their baseline) and "dependent-related-500".
DEPENDENT_PREFIX = "dependent-"
CONDITION_PATTERN = re.compile(r"^(?:dependent-)?(related|unrelated)-(\d+)$")
STRATEGY_ORDER = ("query_only", "fixed_window", "query_rewriting")
METHOD_ORDER = ("bm25", "e5", "rrf")
STRATEGY_PAIRS = (
    ("query_rewriting", "query_only"),
    ("query_rewriting", "fixed_window"),
    ("fixed_window", "query_only"),
)
LABEL_TYPES = ("single", "multi")


class AnalysisInputError(RuntimeError):
    """Raised when reports, cases, or labels cannot be analyzed together."""


# ---------------------------------------------------------------- loading


def read_jsonl(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise AnalysisInputError(f"cannot read {path}: {error}") from error
    records = []
    for number, line in enumerate(lines, start=1):
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise AnalysisInputError(f"invalid JSON at {path}:{number}") from error
        if not isinstance(value, dict):
            raise AnalysisInputError(f"expected object at {path}:{number}")
        records.append(value)
    return records


def load_cases(path: Path) -> dict[str, dict]:
    cases: dict[str, dict] = {}
    for record in read_jsonl(path):
        case_id = record.get("case_id")
        if not isinstance(case_id, str) or case_id in cases:
            raise AnalysisInputError(f"missing or duplicate case_id in {path}")
        for field in ("task_id", "condition_id"):
            if not isinstance(record.get(field), str) or not record[field]:
                raise AnalysisInputError(f"case {case_id} has no {field}")
        cases[case_id] = {
            "task_id": record["task_id"],
            "condition_id": record["condition_id"],
        }
    if not cases:
        raise AnalysisInputError(f"case file {path} is empty")
    return cases


def load_label_types(path: Path) -> dict[str, str]:
    """Map task_id to 'single' or 'multi' by its number of core gold skills."""
    label_types: dict[str, str] = {}
    for record in read_jsonl(path):
        task_id = record.get("task_id")
        core = record.get("core_gt_ids")
        if not isinstance(task_id, str) or not isinstance(core, list) or not core:
            raise AnalysisInputError(f"invalid gold record in {path}")
        label_types[task_id] = "single" if len(core) == 1 else "multi"
    return label_types


def load_report(path: Path, cases: dict[str, dict], allow_incomplete: bool) -> dict:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise AnalysisInputError(f"cannot read report {path}: {error}") from error
    run = report.get("run")
    if not isinstance(run, dict) or not all(
        isinstance(run.get(key), str) for key in ("run_id", "strategy", "method")
    ):
        raise AnalysisInputError(f"report {path} has no single run configuration")
    if not report.get("complete"):
        if not allow_incomplete:
            raise AnalysisInputError(
                f"report {path} is incomplete; rerun the failed cases, or pass "
                "--allow-incomplete for a diagnostic analysis"
            )
        if report.get("incomplete_policy") != "zero":
            raise AnalysisInputError(
                f"incomplete report {path} must be scored with "
                "--incomplete-policy zero"
            )
    per_case = report.get("per_case")
    if not isinstance(per_case, list):
        raise AnalysisInputError(f"report {path} has no per_case list")
    entries: dict[str, dict] = {}
    for entry in per_case:
        case_id = entry.get("case_id")
        if case_id in entries:
            raise AnalysisInputError(f"report {path} repeats case {case_id}")
        metrics = entry.get("metrics")
        if not isinstance(metrics, dict) or any(
            not isinstance(metrics.get(name), (int, float)) for name in METRIC_NAMES
        ):
            raise AnalysisInputError(f"report {path}: case {case_id} has no metrics")
        entries[case_id] = {
            "status": entry.get("status"),
            "metrics": {name: float(metrics[name]) for name in METRIC_NAMES},
        }
    if set(entries) != set(cases):
        missing = sorted(set(cases) - set(entries))[:3]
        extra = sorted(set(entries) - set(cases))[:3]
        raise AnalysisInputError(
            f"report {path} does not cover the case file "
            f"(missing {missing}, unexpected {extra})"
        )
    return {
        "path": str(path),
        "run_id": run["run_id"],
        "strategy": run["strategy"],
        "method": run["method"],
        "complete": bool(report.get("complete")),
        "cases": entries,
    }


# ------------------------------------------------------------- statistics


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def bootstrap_ci(
    values: list[float], samples: int, seed: int
) -> tuple[float, float] | None:
    """Percentile 95% interval of the mean, resampling tasks with replacement."""
    if len(values) < 2 or samples <= 0:
        return None
    generator = random.Random(seed)
    count = len(values)
    means = sorted(
        sum(values[generator.randrange(count)] for _ in range(count)) / count
        for _ in range(samples)
    )
    low = means[int(0.025 * (samples - 1))]
    high = means[int(round(0.975 * (samples - 1)))]
    return low, high


def paired_difference(
    left: dict[str, dict[str, float]],
    right: dict[str, dict[str, float]],
    samples: int,
    seed: int,
) -> dict:
    """Compare two {task_id: metrics} maps on their shared tasks (left - right)."""
    tasks = sorted(set(left) & set(right))
    if set(left) != set(right):
        raise AnalysisInputError("paired comparison has unmatched tasks")
    result = {"tasks": len(tasks), "metrics": {}}
    for name in METRIC_NAMES:
        differences = [left[task][name] - right[task][name] for task in tasks]
        interval = bootstrap_ci(differences, samples, seed)
        result["metrics"][name] = {
            "left_mean": mean([left[task][name] for task in tasks]),
            "right_mean": mean([right[task][name] for task in tasks]),
            "mean_difference": mean(differences),
            "ci95": list(interval) if interval else None,
            "wins": sum(1 for value in differences if value > 1e-12),
            "ties": sum(1 for value in differences if abs(value) <= 1e-12),
            "losses": sum(1 for value in differences if value < -1e-12),
        }
    return result


# --------------------------------------------------------------- analysis


def condition_prefix(condition: str) -> str:
    return DEPENDENT_PREFIX if condition.startswith(DEPENDENT_PREFIX) else ""


def is_baseline(condition: str) -> bool:
    return condition in (NO_HISTORY, DEPENDENT_PREFIX + NO_HISTORY)


def baseline_condition(conditions) -> str:
    """The No History condition of a case file (main or history-dependent).

    The two case files are analyzed separately; a file that mixes them has
    no single baseline and is rejected.
    """
    prefixes = {condition_prefix(c) for c in conditions}
    if len(prefixes) > 1:
        raise AnalysisInputError(
            "the case file mixes main and history-dependent conditions; "
            "analyze each case file separately"
        )
    return (prefixes.pop() if prefixes else "") + NO_HISTORY


def condition_sort_key(condition: str) -> tuple:
    if is_baseline(condition):
        return (0, "", 0)
    if condition == ALL_HISTORY:
        return (3, "", 0)
    match = CONDITION_PATTERN.match(condition)
    if match:
        return (1, match.group(1), int(match.group(2)))
    return (2, condition, 0)


def ordered(values, order: tuple[str, ...]) -> list[str]:
    known = [value for value in order if value in values]
    return known + sorted(set(values) - set(order))


def task_metrics(
    run: dict,
    cases: dict[str, dict],
    condition: str,
    task_filter: set[str] | None,
    baseline: str = NO_HISTORY,
) -> dict[str, dict[str, float]]:
    """{task_id: metrics} for one run and condition (ALL_HISTORY = task mean)."""
    grouped: dict[str, list[dict[str, float]]] = {}
    for case_id, case in cases.items():
        if task_filter is not None and case["task_id"] not in task_filter:
            continue
        if condition == ALL_HISTORY:
            if case["condition_id"] == baseline:
                continue
        elif case["condition_id"] != condition:
            continue
        grouped.setdefault(case["task_id"], []).append(run["cases"][case_id]["metrics"])
    return {
        task: {name: mean([m[name] for m in rows]) for name in METRIC_NAMES}
        for task, rows in grouped.items()
    }


def summarize(
    runs: list[dict], cases: dict[str, dict], label_types: dict[str, str]
) -> list[dict]:
    rows = []
    conditions = sorted({c["condition_id"] for c in cases.values()}, key=condition_sort_key)
    for run in runs:
        for group in ("all", *LABEL_TYPES):
            for condition in conditions:
                selected = [
                    case_id
                    for case_id, case in cases.items()
                    if case["condition_id"] == condition
                    and (group == "all" or label_types[case["task_id"]] == group)
                ]
                if not selected:
                    continue
                statuses = [run["cases"][c]["status"] for c in selected]
                rows.append(
                    {
                        "method": run["method"],
                        "strategy": run["strategy"],
                        "label_type": group,
                        "condition_id": condition,
                        "cases": len(selected),
                        "failed": sum(1 for s in statuses if s != "success"),
                        "metrics": {
                            name: mean([run["cases"][c]["metrics"][name] for c in selected])
                            for name in METRIC_NAMES
                        },
                    }
                )
    return rows


def analyze(
    runs: list[dict],
    cases: dict[str, dict],
    label_types: dict[str, str],
    *,
    samples: int,
    seed: int,
) -> dict:
    missing_labels = sorted({c["task_id"] for c in cases.values()} - set(label_types))
    if missing_labels:
        raise AnalysisInputError(f"no gold record for tasks {missing_labels[:3]}")
    keys = [(run["strategy"], run["method"]) for run in runs]
    if len(keys) != len(set(keys)):
        raise AnalysisInputError("two reports have the same strategy and method")

    conditions = sorted({c["condition_id"] for c in cases.values()}, key=condition_sort_key)
    baseline = baseline_condition(conditions)
    history_conditions = [c for c in conditions if c != baseline]
    if history_conditions:
        history_conditions.append(ALL_HISTORY)
    groups: dict[str, set[str] | None] = {"all": None}
    for label in LABEL_TYPES:
        groups[label] = {t for t, kind in label_types.items() if kind == label}

    def comparison(left_run, left_cond, right_run, right_cond, task_filter):
        left = task_metrics(left_run, cases, left_cond, task_filter, baseline)
        right = task_metrics(right_run, cases, right_cond, task_filter, baseline)
        if not left:
            return None
        return paired_difference(left, right, samples, seed)

    versus_no_history = []
    related_versus_unrelated = []
    strategy_comparisons = []
    for group, task_filter in groups.items():
        for run in runs:
            if baseline in conditions:
                for condition in history_conditions:
                    result = comparison(run, condition, run, baseline, task_filter)
                    if result:
                        versus_no_history.append(
                            {"method": run["method"], "strategy": run["strategy"],
                             "label_type": group, "condition_id": condition,
                             "baseline_condition_id": baseline, **result}
                        )
            lengths = sorted(
                {int(m.group(2)) for c in conditions if (m := CONDITION_PATTERN.match(c))}
            )
            for length in lengths:
                prefix = condition_prefix(baseline)
                related, unrelated = f"{prefix}related-{length}", f"{prefix}unrelated-{length}"
                if related in conditions and unrelated in conditions:
                    result = comparison(run, related, run, unrelated, task_filter)
                    if result:
                        related_versus_unrelated.append(
                            {"method": run["method"], "strategy": run["strategy"],
                             "label_type": group, "length": length, **result}
                        )
        by_key = {(run["strategy"], run["method"]): run for run in runs}
        methods = ordered({run["method"] for run in runs}, METHOD_ORDER)
        for method in methods:
            for left_strategy, right_strategy in STRATEGY_PAIRS:
                left_run = by_key.get((left_strategy, method))
                right_run = by_key.get((right_strategy, method))
                if not left_run or not right_run:
                    continue
                for condition in conditions + ([ALL_HISTORY] if history_conditions else []):
                    result = comparison(left_run, condition, right_run, condition, task_filter)
                    if result:
                        strategy_comparisons.append(
                            {"method": method, "left": left_strategy,
                             "right": right_strategy, "label_type": group,
                             "condition_id": condition, **result}
                        )

    tasks = {c["task_id"] for c in cases.values()}
    return {
        "schema_version": SCHEMA_VERSION,
        "settings": {"bootstrap_samples": samples, "seed": seed, "ci": "percentile 95%, tasks resampled"},
        "inputs": {
            "cases": len(cases),
            "tasks": len(tasks),
            "single_label_tasks": sum(1 for t in tasks if label_types[t] == "single"),
            "multi_label_tasks": sum(1 for t in tasks if label_types[t] == "multi"),
            "conditions": conditions,
            "runs": [
                {key: run[key] for key in ("run_id", "strategy", "method", "complete", "path")}
                | {"failed_cases": sum(1 for e in run["cases"].values() if e["status"] != "success")}
                for run in runs
            ],
        },
        "summary": summarize(runs, cases, label_types),
        "versus_no_history": versus_no_history,
        "related_versus_unrelated": related_versus_unrelated,
        "strategy_comparisons": strategy_comparisons,
    }


# ----------------------------------------------------------------- output


def fmt(value: float) -> str:
    return f"{value:.3f}"


def fmt_diff(entry: dict, metric: str) -> str:
    values = entry["metrics"][metric]
    text = f"{values['mean_difference']:+.3f}"
    if values["ci95"]:
        low, high = values["ci95"]
        text += f" [{low:+.3f}, {high:+.3f}]"
    return text


def wtl(entry: dict, metric: str) -> str:
    values = entry["metrics"][metric]
    return f"{values['wins']}/{values['ties']}/{values['losses']}"


def render_markdown(analysis: dict, primary: str) -> str:
    inputs = analysis["inputs"]
    lines = [
        "# Retrieval Analysis",
        "",
        f"{inputs['cases']} cases, {inputs['tasks']} tasks "
        f"({inputs['single_label_tasks']} single-label, "
        f"{inputs['multi_label_tasks']} multi-label). "
        f"Differences are paired by task; brackets give a 95% bootstrap "
        f"interval over tasks ({analysis['settings']['bootstrap_samples']} "
        f"samples, seed {analysis['settings']['seed']}). W/T/L counts tasks "
        f"where the first side is better / equal / worse on {primary}. "
        f"`all-history` averages each task over all nonempty histories first.",
        "",
        "## Runs",
        "",
        "| Method | Strategy | Run ID | Complete | Failed cases |",
        "|---|---|---|---|---|",
    ]
    for run in analysis["inputs"]["runs"]:
        lines.append(
            f"| {run['method']} | {run['strategy']} | {run['run_id']} | "
            f"{'yes' if run['complete'] else 'NO'} | {run['failed_cases']} |"
        )

    lines += ["", "## Mean Metrics by Condition (all tasks)", "",
              "| Method | Strategy | Condition | Cases | Failed | "
              + " | ".join(METRIC_NAMES) + " |",
              "|---|---|---|---|---|" + "---|" * len(METRIC_NAMES)]
    for row in analysis["summary"]:
        if row["label_type"] != "all":
            continue
        lines.append(
            f"| {row['method']} | {row['strategy']} | {row['condition_id']} | "
            f"{row['cases']} | {row['failed']} | "
            + " | ".join(fmt(row["metrics"][name]) for name in METRIC_NAMES) + " |"
        )

    sections = (
        ("versus_no_history", "History Condition minus No History",
         lambda e: f"{e['method']} | {e['strategy']} | {e['condition_id']}",
         "Method | Strategy | Condition"),
        ("related_versus_unrelated", "Related minus Unrelated (same length)",
         lambda e: f"{e['method']} | {e['strategy']} | {e['length']}",
         "Method | Strategy | Length"),
        ("strategy_comparisons", "Strategy Comparisons (same case, same method)",
         lambda e: f"{e['method']} | {e['left']} − {e['right']} | {e['condition_id']}",
         "Method | Comparison | Condition"),
    )
    for group in ("all", *LABEL_TYPES):
        suffix = "" if group == "all" else f" — {group}-label tasks"
        for key, title, label, header in sections:
            entries = [e for e in analysis[key] if e["label_type"] == group]
            if not entries:
                continue
            lines += ["", f"## {title}{suffix}", "",
                      f"| {header} | Tasks | " + " | ".join(f"Δ {n}" for n in METRIC_NAMES)
                      + f" | W/T/L ({primary}) |",
                      "|---|---|---|---|" + "---|" * len(METRIC_NAMES) + "---|"]
            for entry in entries:
                lines.append(
                    f"| {label(entry)} | {entry['tasks']} | "
                    + " | ".join(fmt_diff(entry, n) for n in METRIC_NAMES)
                    + f" | {wtl(entry, primary)} |"
                )
    return "\n".join(lines) + "\n"


def write_per_case_csv(
    path: Path, runs: list[dict], cases: dict[str, dict], label_types: dict[str, str]
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["method", "strategy", "run_id", "case_id", "task_id",
                         "condition_id", "label_type", "status", *METRIC_NAMES])
        for run in runs:
            for case_id in sorted(cases):
                case = cases[case_id]
                entry = run["cases"][case_id]
                writer.writerow(
                    [run["method"], run["strategy"], run["run_id"], case_id,
                     case["task_id"], case["condition_id"],
                     label_types[case["task_id"]], entry["status"],
                     *(f"{entry['metrics'][n]:.6f}" for n in METRIC_NAMES)]
                )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reports", type=Path, nargs="+", required=True,
                        help="evaluator reports, one per (strategy, method) run")
    parser.add_argument("--cases", type=Path, required=True,
                        help="the case file every report was scored on")
    parser.add_argument("--gold", type=Path, required=True,
                        help="gold file (used only to count relevant skills per task)")
    parser.add_argument("--output-json", type=Path, required=True)
    parser.add_argument("--output-md", type=Path)
    parser.add_argument("--output-csv", type=Path, help="long per-case table for plots")
    parser.add_argument("--bootstrap-samples", type=int, default=10000)
    parser.add_argument("--seed", type=int, default=282)
    parser.add_argument("--primary-metric", choices=METRIC_NAMES, default="MRR@20")
    parser.add_argument("--allow-incomplete", action="store_true",
                        help="accept reports scored with --incomplete-policy zero")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        cases = load_cases(args.cases)
        label_types = load_label_types(args.gold)
        runs = [load_report(path, cases, args.allow_incomplete) for path in args.reports]
        def position(value: str, order: tuple[str, ...]) -> tuple[int, str]:
            return (order.index(value) if value in order else len(order), value)

        runs.sort(key=lambda r: (position(r["method"], METHOD_ORDER),
                                 position(r["strategy"], STRATEGY_ORDER)))
        analysis = analyze(runs, cases, label_types,
                           samples=args.bootstrap_samples, seed=args.seed)
    except AnalysisInputError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(json.dumps(analysis, indent=2) + "\n", encoding="utf-8")
    print(f"analysis: {args.output_json}")
    if args.output_md:
        args.output_md.parent.mkdir(parents=True, exist_ok=True)
        args.output_md.write_text(render_markdown(analysis, args.primary_metric), encoding="utf-8")
        print(f"tables: {args.output_md}")
    if args.output_csv:
        write_per_case_csv(args.output_csv, runs, cases, label_types)
        print(f"per-case table: {args.output_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
