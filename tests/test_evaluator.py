from __future__ import annotations

import unittest

from src.evaluation.evaluate_predictions import evaluate_run


def prediction(
    case_id: str,
    ranked_ids: list[str] | None = None,
    *,
    status: str = "success",
    error: str | None = None,
) -> dict:
    value = {
        "schema_version": "1.0",
        "run_id": "test-run",
        "case_id": case_id,
        "strategy": "query_only",
        "method": "bm25",
        "status": status,
        "ranked_skill_ids": ranked_ids or [],
    }
    if error is not None:
        value["error"] = error
    return value


class EvaluatorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = {
            "case-a": {
                "schema_version": "1.0",
                "case_id": "case-a",
                "task_id": "task-a",
            },
            "case-b": {
                "schema_version": "1.0",
                "case_id": "case-b",
                "task_id": "task-b",
            },
        }
        self.gold = {
            "task-a": {
                "schema_version": "1.0",
                "task_id": "task-a",
                "core_gt_ids": ["skill-a"],
                "relevance": {"skill-a": 3},
            },
            "task-b": {
                "schema_version": "1.0",
                "task_id": "task-b",
                "core_gt_ids": ["skill-b"],
                "relevance": {"skill-b": 3},
            },
        }
        self.pool_ids = {"skill-a", "skill-b", "other"}

    def test_complete_run_is_aggregated(self) -> None:
        report = evaluate_run(
            self.cases,
            self.gold,
            [prediction("case-a", ["skill-a"]), prediction("case-b", ["other"])],
            self.pool_ids,
        )
        self.assertTrue(report["complete"])
        self.assertEqual(report["counts"]["success"], 2)
        self.assertEqual(report["aggregate"]["Hit@1"], 0.5)
        self.assertEqual(report["aggregate"]["MRR@20"], 0.5)

    def test_strict_mode_does_not_average_missing_case(self) -> None:
        report = evaluate_run(
            self.cases,
            self.gold,
            [prediction("case-a", ["skill-a"])],
            self.pool_ids,
        )
        self.assertFalse(report["complete"])
        self.assertIsNone(report["aggregate"])
        self.assertEqual(report["counts"]["missing"], 1)

    def test_zero_policy_scores_missing_and_failed_cases_as_zero(self) -> None:
        report = evaluate_run(
            self.cases,
            self.gold,
            [
                prediction("case-a", ["skill-a"]),
                prediction("case-b", status="error", error="retrieval failed"),
            ],
            self.pool_ids,
            incomplete_policy="zero",
        )
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["error"], 1)
        self.assertEqual(report["aggregate"]["Hit@1"], 0.5)

    def test_strict_mode_reports_failed_case_without_aggregate(self) -> None:
        report = evaluate_run(
            self.cases,
            self.gold,
            [
                prediction("case-a", ["skill-a"]),
                prediction("case-b", status="error", error="retrieval failed"),
            ],
            self.pool_ids,
        )
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["error"], 1)
        self.assertIsNone(report["aggregate"])
        self.assertEqual(report["per_case"][1]["error"], "retrieval failed")

    def test_duplicate_and_unknown_ids_are_invalid(self) -> None:
        duplicate_report = evaluate_run(
            self.cases,
            self.gold,
            [
                prediction("case-a", ["skill-a", "skill-a"]),
                prediction("case-b", ["skill-b"]),
            ],
            self.pool_ids,
        )
        self.assertEqual(duplicate_report["counts"]["invalid"], 1)
        self.assertIsNone(duplicate_report["aggregate"])

        unknown_report = evaluate_run(
            self.cases,
            self.gold,
            [
                prediction("case-a", ["unknown"]),
                prediction("case-b", ["skill-b"]),
            ],
            self.pool_ids,
        )
        self.assertEqual(unknown_report["counts"]["invalid"], 1)
        self.assertIn("unknown IDs", unknown_report["per_case"][0]["error"])


if __name__ == "__main__":
    unittest.main()
