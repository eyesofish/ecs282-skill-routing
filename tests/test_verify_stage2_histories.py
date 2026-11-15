"""Tests for complete Stage 2 history artifact validation."""

from __future__ import annotations

import unittest

from scripts.data.verify_stage2_histories import validate_histories


class Stage2HistoryVerificationTest(unittest.TestCase):
    def test_validates_complete_small_matrix_without_model_dependency(self) -> None:
        base = [
            {
                "case_id": "t__no-history__v1",
                "task_id": "t",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "target request",
                "history": [],
            },
            {
                "case_id": "d__no-history__v1",
                "task_id": "d",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "donor request",
                "history": [],
            },
        ]
        cases = [dict(base[0])]
        metadata = []
        for history_type in ("related", "unrelated"):
            for target in (500, 2000, 4000):
                condition = f"{history_type}-{target}"
                case_id = f"t__{condition}__v1"
                cases.append(
                    {
                        "case_id": case_id,
                        "task_id": "t",
                        "split": "dev",
                        "condition_id": condition,
                        "current_request": "target request",
                        "history": [
                            {"role": "user", "content": "What is the next step?"},
                            {"role": "assistant", "content": "Start with a careful plan."},
                        ],
                    }
                )
                metadata.append(
                    {
                        "case_id": case_id,
                        "status": "success",
                        "donor_task_id": "d" if history_type == "unrelated" else None,
                        "target_tokens": target,
                        "actual_tokens": target,
                    }
                )
        config = {
            "proposal_requirements": {"target_lengths_tokens": [500, 2000, 4000]},
            "implementation_decisions": {"length_tolerance_fraction": 0.05},
        }
        report = validate_histories(
            cases, metadata, base, config, expected_tasks=1, tokenizer=None
        )
        self.assertEqual(report["cases"], 7)
        self.assertEqual(report["generated_histories"], 6)
        self.assertEqual(report["quality_failures"], 0)

    def test_rejects_pilot_style_junk_and_reports_gold_names(self) -> None:
        base, cases, metadata, config = self.matrix()
        report = validate_histories(
            cases, metadata, base, config, expected_tasks=1, tokenizer=None,
            gold=[{"task_id": "t", "core_gt_ids": ["gt/careful-plan"]}],
        )
        self.assertEqual(len(report["gold_skill_name_mentions_for_review"]), 6)
        cases[3]["history"][1]["content"] = "Sure 🚀 here it is."
        with self.assertRaisesRegex(ValueError, "quality problems"):
            validate_histories(cases, metadata, base, config, expected_tasks=1, tokenizer=None)

    def test_rejects_history_from_older_config(self) -> None:
        base, cases, metadata, config = self.matrix()
        config["config_id"] = "history-generation-v3"
        for record in metadata:
            record["config_id"] = "history-generation-v2"
        with self.assertRaisesRegex(ValueError, "not the active"):
            validate_histories(cases, metadata, base, config, expected_tasks=1, tokenizer=None)

    def matrix(self):
        base = [
            {"case_id": f"{task}__no-history__v1", "task_id": task, "split": "dev",
             "condition_id": "no-history", "current_request": f"{task} request", "history": []}
            for task in ("t", "d")
        ]
        cases = [dict(base[0])]
        metadata = []
        for history_type in ("related", "unrelated"):
            for target in (500, 2000, 4000):
                condition = f"{history_type}-{target}"
                case_id = f"t__{condition}__v1"
                cases.append({
                    "case_id": case_id, "task_id": "t", "split": "dev",
                    "condition_id": condition, "current_request": "t request",
                    "history": [
                        {"role": "user", "content": "What is the next step?"},
                        {"role": "assistant", "content": "Start with a careful plan."},
                    ],
                })
                metadata.append({
                    "case_id": case_id, "status": "success", "target_tokens": target,
                    "actual_tokens": target,
                    "donor_task_id": "d" if history_type == "unrelated" else None,
                })
        config = {
            "proposal_requirements": {"target_lengths_tokens": [500, 2000, 4000]},
            "implementation_decisions": {"length_tolerance_fraction": 0.05},
        }
        return base, cases, metadata, config

    def test_rejects_answer_management_language(self) -> None:
        base = [
            {
                "case_id": "t__no-history__v1",
                "task_id": "t",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "target request",
                "history": [],
            },
            {
                "case_id": "d__no-history__v1",
                "task_id": "d",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "donor request",
                "history": [],
            },
        ]
        cases = [dict(base[0])]
        metadata = []
        for history_type in ("related", "unrelated"):
            for target in (500, 2000, 4000):
                condition = f"{history_type}-{target}"
                case_id = f"t__{condition}__v1"
                content = (
                    "Do not expose the skill ID." if target == 2000 else "Is this safe?"
                )
                cases.append(
                    {
                        "case_id": case_id,
                        "task_id": "t",
                        "split": "dev",
                        "condition_id": condition,
                        "current_request": "target request",
                        "history": [
                            {"role": "user", "content": content},
                            {"role": "assistant", "content": "Start with a careful plan."},
                        ],
                    }
                )
                metadata.append(
                    {
                        "case_id": case_id,
                        "status": "success",
                        "donor_task_id": "d" if history_type == "unrelated" else None,
                        "target_tokens": target,
                        "actual_tokens": target,
                    }
                )
        config = {
            "proposal_requirements": {"target_lengths_tokens": [500, 2000, 4000]},
            "implementation_decisions": {"length_tolerance_fraction": 0.05},
        }
        with self.assertRaisesRegex(ValueError, "skill"):
            validate_histories(
                cases, metadata, base, config, expected_tasks=1, tokenizer=None
            )


if __name__ == "__main__":
    unittest.main()
