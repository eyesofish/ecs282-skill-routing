"""The one rule that ties a case_id to its task and history condition.

Predictions are joined to cases by case_id, and cases to gold labels by
task_id. If a case_id could point to another task, a prediction would be scored
against the wrong answers without any error. Every producer, verifier, and the
evaluator therefore uses this function.
"""

from __future__ import annotations


CASE_ID_VERSION = "v1"


def expected_case_id(task_id: str, condition_id: str) -> str:
    return f"{task_id}__{condition_id}__{CASE_ID_VERSION}"


def case_id_problem(case: dict) -> str | None:
    """Return a message if the case's case_id does not match its task and condition."""
    task_id = case.get("task_id")
    condition_id = case.get("condition_id")
    case_id = case.get("case_id")
    if not all(isinstance(value, str) for value in (task_id, condition_id, case_id)):
        return "case_id, task_id, and condition_id must be strings"
    expected = expected_case_id(task_id, condition_id)
    if case_id != expected:
        return (
            f"case_id {case_id!r} does not match task {task_id!r} and condition "
            f"{condition_id!r} (expected {expected!r})"
        )
    return None
