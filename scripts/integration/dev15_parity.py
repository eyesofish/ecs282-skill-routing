"""Compare on-disk Dev15 predictions with independent BM25 rankings."""

import json
from pathlib import Path


def _ranking_problem(row: dict, pool_ids: set[str], side: str, run_id: str, strategy: str,
                     method: str = "bm25") -> str | None:
    fields = {"case_id", "ranked_skill_ids"}
    if side == "runner":
        identity = {
            "schema_version": "1.0", "run_id": run_id, "strategy": strategy, "method": method,
        }
        for name, value in identity.items():
            if row.get(name) != value:
                return f"expected {name}={value!r}, got {row.get(name)!r}"
        if row.get("status") != "success":
            return f"unsuccessful prediction: {row.get('error', row.get('status'))}"
        if "error" in row and not isinstance(row["error"], str):
            return "error must be a string"
        fields.update(identity)
        fields.update(("status", "error"))
    if row.keys() - fields:
        return f"unexpected fields: {sorted(row.keys() - fields)}"

    ids = row.get("ranked_skill_ids")
    if not isinstance(ids, list) or len(ids) != 20:
        return "expected a list of exactly 20 ranked_skill_ids"
    if not all(isinstance(item, str) and item for item in ids):
        return "skill IDs must be nonempty strings"
    if len(set(ids)) != len(ids):
        return "duplicate skill ID"
    for item in ids:
        if item not in pool_ids:
            return f"skill ID outside candidate pool: {item!r}"
    return None


def _read_rankings(path, expected, pool_ids, side, run_id, strategy, differences):
    seen = set()
    rankings = {}
    with Path(path).open("rb") as source:
        for line_number, raw in enumerate(source, 1):
            at = {"side": side, "line": line_number}
            try:
                row = json.loads(raw.decode("utf-8"))
                if not isinstance(row, dict):
                    raise ValueError("expected a JSON object")
                if not isinstance(row.get("case_id"), str) or not row["case_id"]:
                    raise ValueError("expected a record with a nonempty string case_id")
            except ValueError as error:
                differences.append(dict(at, kind="invalid", reason=str(error)))
                continue
            case_id = row["case_id"]
            at["case_id"] = case_id
            if case_id in seen:
                differences.append(dict(at, kind="duplicate"))
                rankings.pop(case_id, None)
                continue
            seen.add(case_id)
            if case_id not in expected:
                differences.append(dict(at, kind="unexpected"))
                continue
            problem = _ranking_problem(row, pool_ids, side, run_id, strategy)
            if problem:
                differences.append(dict(at, kind="invalid", reason=problem))
                continue
            rankings[case_id] = row["ranked_skill_ids"]
    for case_id in sorted(expected - seen):
        differences.append({"side": side, "kind": "missing", "case_id": case_id})
    return rankings


def compare_files(case_ids, pool_ids, predictions_path, reference_path, run_id,
                  *, strategy="query_only", expected_count=15) -> dict:
    """Count differing positions only in complete, valid, uniquely paired records."""
    ordered_ids = list(case_ids)
    expected = set(ordered_ids)
    differences = []
    if len(ordered_ids) != expected_count or len(expected) != expected_count:
        differences.append({"kind": "invalid_cohort", "reason": f"expected {expected_count} distinct case IDs"})
    predictions = _read_rankings(predictions_path, expected, pool_ids, "runner", run_id, strategy, differences)
    reference = _read_rankings(reference_path, expected, pool_ids, "reference", run_id, strategy, differences)
    compared_cases = 0
    mismatch_count = 0
    for case_id in dict.fromkeys(ordered_ids):
        if case_id not in predictions or case_id not in reference:
            continue
        compared_cases += 1
        different_ranks = [
            (rank, runner_id, reference_id)
            for rank, (runner_id, reference_id) in enumerate(
                zip(predictions[case_id], reference[case_id]), 1
            )
            if runner_id != reference_id
        ]
        if different_ranks:
            mismatch_count += len(different_ranks)
            first_rank, runner_id, reference_id = different_ranks[0]
            differences.append({
                "case_id": case_id, "kind": "rank_mismatch", "rank": first_rank,
                "runner_id": runner_id, "reference_id": reference_id,
            })
    return {
        "status": "failed" if differences else "passed",
        "expected_cases": len(expected),
        "compared_cases": compared_cases,
        "compared_positions": 20 * compared_cases,
        "mismatch_count": mismatch_count,
        "differences": differences,
    }
