"""Tests for planning, retrying, and materializing fixed histories."""

from __future__ import annotations

import json
import unittest

from scripts.data.generate_histories import (
    GenerationError,
    generate_one,
    materialize_cases,
    parse_history_response,
    plan_jobs,
)


class WhitespaceTokenizer:
    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        self.assert_no_special_tokens(add_special_tokens)
        return list(range(len(text.split())))

    @staticmethod
    def assert_no_special_tokens(value: bool) -> None:
        if value:
            raise AssertionError("special tokens must not be counted")


class GenerateHistoriesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base_cases = [
            {
                "schema_version": "1.0",
                "case_id": "a__no-history__v1",
                "task_id": "a",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "target request a",
                "history": [],
            },
            {
                "schema_version": "1.0",
                "case_id": "b__no-history__v1",
                "task_id": "b",
                "split": "dev",
                "condition_id": "no-history",
                "current_request": "donor request b",
                "history": [],
            },
        ]

    def test_plans_six_histories_per_task(self) -> None:
        jobs = plan_jobs(self.base_cases, {"a": "b", "b": "a"})
        self.assertEqual(len(jobs), 12)
        self.assertEqual(jobs[0].case_id, "a__related-500__v1")
        unrelated = next(job for job in jobs if job.case_id == "a__unrelated-500__v1")
        self.assertEqual(unrelated.donor_task_id, "b")
        self.assertEqual(unrelated.donor_request, "donor request b")

    def test_parse_accepts_fenced_json_but_rejects_bad_roles(self) -> None:
        valid = '```json\n[{"role":"user","content":"q"},{"role":"assistant","content":"a"}]\n```'
        self.assertEqual(len(parse_history_response(valid)), 2)
        invalid = '[{"role":"assistant","content":"wrong"}]'
        with self.assertRaises(GenerationError):
            parse_history_response(invalid)

    def test_generation_retries_length_and_materializes_model_safe_case(self) -> None:
        job = plan_jobs(self.base_cases, {"a": "b", "b": "a"})[0]
        responses = iter(
            [
                json.dumps(
                    [
                        {"role": "user", "content": "too short"},
                        {"role": "assistant", "content": "still short"},
                    ]
                ),
                json.dumps(
                    [
                        {"role": "user", "content": " ".join(["u"] * 250)},
                        {"role": "assistant", "content": " ".join(["a"] * 250)},
                    ]
                ),
            ]
        )
        record = generate_one(
            job,
            "{{CURRENT_REQUEST}} {{TARGET_TOKENS}}",
            WhitespaceTokenizer(),
            lambda _prompt, _limit: next(responses),
            tolerance=0.05,
            max_new_tokens=600,
            max_attempts=2,
        )
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["attempt_count"], 2)
        cases, metadata = materialize_cases(
            [self.base_cases[0]], {job.case_id: record}, [job]
        )
        self.assertEqual(len(cases), 2)
        self.assertNotIn("target_tokens", cases[1])
        self.assertNotIn("history", metadata[0])


if __name__ == "__main__":
    unittest.main()
