from __future__ import annotations

import unittest

from scripts.data.create_stage1_cases import CasePreparationError, create_records


class CreateStage1CasesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.task_ids = ["single-a", "multi", "single-b"]
        self.tasks = {
            task_id: {"task_id": task_id, "instruction_text": f"Request {task_id}"}
            for task_id in self.task_ids
        }
        self.relevance = {
            "single-a": {
                "task_type": "clean",
                "core_gt_ids": ["skill-a"],
                "relevance": {"skill-a": 3, "outside-tier": 1},
            },
            "multi": {
                "task_type": "mixed",
                "core_gt_ids": ["skill-b", "skill-c"],
                "relevance": {"skill-b": 3, "skill-c": 2, "skill-d": 1},
            },
            "single-b": {
                "task_type": "clean",
                "core_gt_ids": ["skill-d"],
                "relevance": {"skill-d": 3},
            },
        }
        self.candidate_ids = {"skill-a", "skill-b", "skill-c", "skill-d"}

    def test_separates_labels_and_filters_relevance_to_hard_pool(self) -> None:
        cases, gold, details = create_records(
            self.task_ids, self.tasks, self.relevance, self.candidate_ids
        )
        self.assertEqual(len(cases), 3)
        self.assertEqual(cases[0]["history"], [])
        self.assertEqual(cases[0]["current_request"], "Request single-a")
        self.assertNotIn("core_gt_ids", cases[0])
        self.assertEqual(gold[0]["core_gt_ids"], ["skill-a"])
        self.assertEqual(gold[0]["relevance"], {"skill-a": 3})
        self.assertEqual(details[0]["source_relevance_count"], 2)
        self.assertEqual(details[0]["graded_relevance_count"], 1)

    def test_rejects_core_gold_outside_hard_pool(self) -> None:
        self.relevance["single-a"]["core_gt_ids"] = ["missing-core"]
        with self.assertRaisesRegex(CasePreparationError, "outside the Hard pool"):
            create_records(
                self.task_ids, self.tasks, self.relevance, self.candidate_ids
            )


if __name__ == "__main__":
    unittest.main()
