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
            }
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
                            {"role": "user", "content": "question"},
                            {"role": "assistant", "content": "answer"},
                        ],
                    }
                )
                metadata.append(
                    {
                        "case_id": case_id,
                        "status": "success",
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

    def test_rejects_answer_management_language(self) -> None:
        base = [
            {
                "case_id": "t__no-history__v1",
                "task_id": "t",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "target request",
                "history": [],
            }
        ]
        cases = [dict(base[0])]
        metadata = []
        for history_type in ("related", "unrelated"):
            for target in (500, 2000, 4000):
                condition = f"{history_type}-{target}"
                case_id = f"t__{condition}__v1"
                content = "do not expose the skill ID" if target == 2000 else "safe text"
                cases.append(
                    {
                        "case_id": case_id,
                        "task_id": "t",
                        "split": "dev",
                        "condition_id": condition,
                        "current_request": "target request",
                        "history": [
                            {"role": "user", "content": content},
                            {"role": "assistant", "content": "answer"},
                        ],
                    }
                )
                metadata.append(
                    {
                        "case_id": case_id,
                        "status": "success",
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
