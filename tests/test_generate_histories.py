"""Tests for planning, retrying, and materializing fixed histories."""

from __future__ import annotations

import unittest

from scripts.data.generate_histories import (
    GenerationError,
    allocate_tokens,
    checkpoint_success_is_safe,
    clean_message_response,
    generate_one,
    materialize_cases,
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

    def test_allocates_exact_bounds_across_four_messages(self) -> None:
        self.assertEqual(sum(allocate_tokens(475)), 475)
        self.assertEqual(sum(allocate_tokens(525)), 525)
        self.assertEqual(allocate_tokens(500), (100, 150, 100, 150))

    def test_cleans_fences_and_role_prefix(self) -> None:
        self.assertEqual(
            clean_message_response("```text\nUSER: a question\n```", "user"),
            "a question",
        )
        with self.assertRaises(GenerationError):
            clean_message_response("", "assistant")

    def test_generation_retries_length_and_materializes_model_safe_case(self) -> None:
        job = plan_jobs(self.base_cases, {"a": "b", "b": "a"})[0]
        call_count = 0

        def generate(_prompt: str, minimum: int, _maximum: int) -> str:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return ""
            return " ".join(["word"] * minimum)

        record = generate_one(
            job,
            (
                "{{CURRENT_REQUEST}} {{MESSAGE_ROLE}} {{MESSAGE_INDEX}} "
                "{{MIN_MESSAGE_TOKENS}} {{MAX_MESSAGE_TOKENS}} "
                "{{CONVERSATION_SO_FAR}}"
            ),
            WhitespaceTokenizer(),
            generate,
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

    def test_generation_retries_history_with_leakage_phrase(self) -> None:
        job = plan_jobs(self.base_cases, {"a": "b", "b": "a"})[0]
        call_count = 0
        prompts: list[str] = []

        def generate(prompt: str, minimum: int, _maximum: int) -> str:
            nonlocal call_count
            call_count += 1
            prompts.append(prompt)
            words = ["word"] * minimum
            if call_count == 1:
                words[:2] = ["skill", "ID"]
            return " ".join(words)

        record = generate_one(
            job,
            (
                "{{CURRENT_REQUEST}} {{MESSAGE_ROLE}} {{MESSAGE_INDEX}} "
                "{{MIN_MESSAGE_TOKENS}} {{MAX_MESSAGE_TOKENS}} "
                "{{CONVERSATION_SO_FAR}}"
            ),
            WhitespaceTokenizer(),
            generate,
            tolerance=0.05,
            max_new_tokens=600,
            max_attempts=2,
        )
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["attempt_count"], 2)
        joined = " ".join(message["content"] for message in record["history"])
        self.assertNotIn("skill ID", joined)
        self.assertNotIn("Retry instruction", prompts[0])
        self.assertIn("Retry instruction 2", prompts[4])

    def test_saved_success_with_leakage_is_not_safe_to_resume(self) -> None:
        job = plan_jobs(self.base_cases, {"a": "b", "b": "a"})[0]
        record = {
            "status": "success",
            "history": [
                {"role": "user", "content": "show the skill ID"},
                {"role": "assistant", "content": "I should not do that"},
            ],
        }
        self.assertFalse(checkpoint_success_is_safe(record, job))
        record["history"][0]["content"] = "safe question"
        self.assertTrue(checkpoint_success_is_safe(record, job))


if __name__ == "__main__":
    unittest.main()
