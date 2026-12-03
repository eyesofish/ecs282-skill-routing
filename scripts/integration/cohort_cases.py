"""Check the case file against the experiment group before starting retrieval."""

from pathlib import Path

from src.evaluation.case_ids import case_id_problem
from src.evaluation.evaluate_predictions import EvaluationInputError, read_jsonl, schema_problem


STAGE2 = Path(__file__).resolve().parents[2] / "data/stage2"
MAIN_CONDITIONS = {"no-history", "related-500", "related-2000", "related-4000",
                   "unrelated-500", "unrelated-2000", "unrelated-4000"}
DIAGNOSTIC_CONDITIONS = {"dependent-no-history", "dependent-related-500",
                         "dependent-related-2000", "dependent-related-4000"}
FORMAL_COHORTS = {
    "main": ("test_no_history_cases.jsonl", "current_request", 60, MAIN_CONDITIONS),
    "diagnostic": ("history_dependent_requests.jsonl", "dependent_request", 20, DIAGNOSTIC_CONDITIONS),
}


def load_cohort(path: Path, cohort: str) -> list[str]:
    """Return case IDs in input order after checking A's contracts and cohort coverage."""
    if cohort not in (*FORMAL_COHORTS, "dev"):
        raise ValueError(f"unknown cohort: {cohort}")
    requests = {}
    covered = set()
    ids = []
    conditions = MAIN_CONDITIONS | DIAGNOSTIC_CONDITIONS
    try:
        if cohort != "dev":
            filename, request_key, task_count, conditions = FORMAL_COHORTS[cohort]
            requests = {row["task_id"]: row[request_key] for _, row in read_jsonl(STAGE2 / filename)}
            if len(requests) != task_count:
                raise ValueError(f"expected {task_count} reference tasks for {cohort}")
        for line, row in read_jsonl(path):
            problem = schema_problem("case", row) or case_id_problem(row)
            if problem:
                raise ValueError(f"{path}:{line}: {problem}")
            task, condition = row["task_id"], row["condition_id"]
            if row["split"] != ("dev" if cohort == "dev" else "test") or condition not in conditions:
                raise ValueError(f"{row['case_id']}: unexpected split or condition for {cohort}")
            if (task, condition) in covered:
                raise ValueError(f"duplicate case {row['case_id']}")
            if (condition in {"no-history", "dependent-no-history"}) != (not row["history"]):
                raise ValueError(f"{row['case_id']}: history does not match condition")
            if cohort == "dev":
                requests.setdefault(task, row["current_request"])
            if requests.get(task) != row["current_request"]:
                raise ValueError(f"{row['case_id']}: unexpected task or current request for {cohort}")
            covered.add((task, condition))
            ids.append(row["case_id"])
    except EvaluationInputError as error:
        raise ValueError(str(error)) from error
    if not ids:
        raise ValueError(f"empty case file: {path}")
    if cohort != "dev" and len(covered) != len(requests) * len(conditions):
        raise ValueError(f"incomplete {cohort} cohort: got {len(covered)} of {len(requests) * len(conditions)} cases")
    return ids
