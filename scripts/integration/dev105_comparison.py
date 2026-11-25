"""Join the three strict dev reports, original rankings and query audits by case ID."""

import csv
from itertools import combinations
from pathlib import Path

from scripts.integration.dev15_stages import _records
from scripts.integration.run_dev15_bm25 import write_json
from src.analysis.analyze_runs import load_cases, load_report, STRATEGY_ORDER
from src.evaluation.metrics import METRIC_NAMES


def index_rows(path, cases):
    rows = {}
    for row in _records(path):
        key = row["case_id"]
        if key not in cases or key in rows:
            raise ValueError(f"{path}: unexpected or duplicate case {key}")
        rows[key] = row
    if rows.keys() != cases.keys():
        raise ValueError(f"{path}: missing cases {sorted(cases.keys() - rows.keys())}")
    return rows


def check_window(case, baseline, fixed, ranks_equal):
    key = case["case_id"]
    current = case["current_request"]
    window = fixed["window"]
    kept, total = window["history_messages_kept"], window["history_messages_total"]
    if (window["current_tokens_before"] != baseline["query_tokens_before"]
            or total != len(case["history"]) or not 0 <= kept <= total
            or window["history_clipped"] != (kept < total or window["partial_oldest"])
            or (window["partial_oldest"] and not kept)):
        raise ValueError(f"{key}: inconsistent fixed-window audit")
    if kept:
        if fixed["truncated"] or fixed["query_tokens_before"] > 256:
            raise ValueError(f"{key}: retained history crowds out the current request")
        oldest, *newer = case["history"][-kept:]
        prefix = f"{current}\n{oldest['role']}: "
        tail = "".join(f"\n{msg['role']}: {msg['content']}" for msg in newer)
        assembled = window["assembled_query"]
        stop = len(assembled) - len(tail)
        fragment = assembled[len(prefix):stop]
        if (not assembled.startswith(prefix) or not assembled.endswith(tail)
                or not oldest["content"].endswith(fragment) or not fragment.strip()
                or window["partial_oldest"] != (fragment != oldest["content"])):
            raise ValueError(f"{key}: assembled query does not preserve the current request and source history tail")
    else:
        same_query = all(fixed[field] == baseline[field] for field in
                         ("effective_query", "query_tokens_before", "query_tokens_after", "truncated"))
        if not (window["assembled_query"] == current and same_query and ranks_equal):
            raise ValueError(f"{key}: current-only text or ordered top 20 differs between strategies")


def write_comparison(out: Path, cases_path: Path) -> dict:
    """Called after strict scoring. All tables are debugging artifacts for the provisional split."""
    cases = load_cases(cases_path)
    originals = index_rows(cases_path, cases)
    scores, predictions, audits = {}, {}, {}
    for strategy in STRATEGY_ORDER:
        folder = out / strategy
        report = load_report(folder / "evaluation.json", cases, allow_incomplete=False)
        if report["strategy"] != strategy or report["method"] != "bm25":
            raise ValueError(f"{folder}: unexpected evaluator run")
        scores[strategy] = report["cases"]
        predictions[strategy] = index_rows(folder / "runner/predictions.jsonl", cases)
        audits[strategy] = index_rows(folder / "runner/query-audit.jsonl", cases)

    rows = []
    examples = {}
    no_history = clipped = current_truncated = 0
    usage = dict(prompt_tokens=0, completion_tokens=0, total_tokens=0, latency_ms=0.0)
    for key, labels in cases.items():
        ranks = {s: predictions[s][key]["ranked_skill_ids"] for s in STRATEGY_ORDER}
        baseline, fixed, rewrite = (audits[s][key] for s in STRATEGY_ORDER)
        check_window(originals[key], baseline, fixed, ranks["query_only"] == ranks["fixed_window"])
        window = fixed["window"]
        no_history += not originals[key]["history"]
        clipped += window["history_clipped"]
        current_truncated += window["current_tokens_before"] > 256
        api = rewrite["rewrite"]
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            usage[name] += api["usage"][name]
        usage["latency_ms"] += api["latency_ms"]

        row = dict(case_id=key, **labels, history_messages=window["history_messages_total"],
                   kept_messages=window["history_messages_kept"], partial_oldest=window["partial_oldest"],
                   current_tokens=window["current_tokens_before"], fixed_tokens=fixed["query_tokens_after"],
                   rewrite_tokens=rewrite["query_tokens_after"])
        for strategy in STRATEGY_ORDER:
            row[f"{strategy}_top1"] = ranks[strategy][0]
            for metric in METRIC_NAMES:
                row[f"{strategy}_{metric}"] = scores[strategy][key]["metrics"][metric]
        for left, right in combinations(STRATEGY_ORDER, 2):
            pairs = zip(ranks[left], ranks[right], strict=True)
            row[f"{left}_vs_{right}_first_difference"] = next(
                (i for i, (a, b) in enumerate(pairs, 1) if a != b), None)
            row[f"{left}_vs_{right}_overlap"] = len(set(ranks[left]).intersection(ranks[right]))
        rows.append(row)
        for label, matches in (
            ("empty_history", not originals[key]["history"]),
            ("current_fills_window", originals[key]["history"] and window["current_tokens_before"] >= 256),
            ("history_changes_top1", row["query_only_top1"] != row["fixed_window_top1"]),
            ("three_distinct_top1", len({r[0] for r in ranks.values()}) == 3),
        ):
            if matches and label not in examples:
                examples[label] = {"case_id": key, "history_messages_kept": row["kept_messages"],
                                   "top1": {s: ranks[s][0] for s in STRATEGY_ORDER},
                                   "rewrite": api["query"]}

    with (out / "paired.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = {"scope": "provisional v3.3 development diagnostics", "paired_cases": len(rows),
               "no_history_matching_queries_and_top20": no_history,
               "fixed_window_history_clipped": clipped, "current_requests_over_budget": current_truncated,
               "rewrite_calls": len(rows), "original_rewrite_usage": usage,
               "examples": examples}
    write_json(out / "comparison.json", summary)
    return summary
