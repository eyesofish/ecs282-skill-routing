"""Tests for v3 history planning, turn assembly, retries, and materialization."""

from __future__ import annotations

import itertools
import json
import re
import unittest
from pathlib import Path

from scripts.data.generate_histories import (
    GenerationError,
    GenerationSettings,
    assistant_goal,
    goal_fact_schedule,
    stable_seed,
    checkpoint_success_is_safe,
    dependent_base_cases,
    fit_to_cap,
    generate_one,
    materialize_cases,
    next_history_attempt,
    pack_required_groups,
    plan_dependent_jobs,
    plan_jobs,
    render_turn_prompt,
    required_fact_groups,
)
from scripts.data.history_tokenization import count_history_tokens


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "prompts/history/v3/turn.md").read_text("utf-8")
SKELETON = json.loads((ROOT / "prompts/history/v3/skeleton.json").read_text("utf-8"))
GENERATION = json.loads(
    (ROOT / "data/config/history_generation_v1.json").read_text("utf-8")
)["implementation_decisions"]["generation"]
CONFIG_ID = "history-generation-v3"


class WhitespaceTokenizer:
    def encode(self, text: str, *, add_special_tokens: bool) -> list[str]:
        if add_special_tokens:
            raise AssertionError("special tokens must not be counted")
        return text.split()


class FakeModel:
    """Writes fresh, never-repeating sentences of roughly the requested length."""

    def __init__(self) -> None:
        self.counter = itertools.count()
        self.prompts: list[str] = []

    def sentence(self, size: int = 10, end: str = ".") -> str:
        return " ".join(f"w{next(self.counter)}" for _ in range(size)) + end

    def __call__(self, prompt: str, _max_new_tokens: int, _seed: int | None = None) -> str:
        self.prompts.append(prompt)
        words = int(re.search(r"about (\d+) words", prompt).group(1))
        sentences = max(1, words // 10)
        # v3.2 requires user turns to ask a question.
        end = "?" if is_user_prompt(prompt) else "."
        return " ".join(self.sentence(end=end) for _ in range(sentences))


def is_user_prompt(prompt: str) -> bool:
    return "The speaker is: user" in prompt


class GenerateHistoriesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.base_cases = [
            {
                "schema_version": "1.0",
                "case_id": f"{task}__no-history__v1",
                "task_id": task,
                "split": "dev",
                "condition_id": "no-history",
                "current_request": request,
                "history": [],
            }
            for task, request in (
                ("a", "Compute the triangle mesh volume from the binary scan file."),
                ("b", "Tune the cruise controller gains for the vehicle simulation."),
            )
        ]
        self.cards = {
            "a": {"task_id": "a", "facts": ["Compute the triangle mesh volume", "from the binary scan file"]},
            "b": {"task_id": "b", "facts": ["Tune the cruise controller gains", "for the vehicle simulation"]},
        }
        self.jobs = plan_jobs(self.base_cases, {"a": "b", "b": "a"}, self.cards)

    def job(self, case_id: str):
        return next(job for job in self.jobs if job.case_id == case_id)

    def test_plans_six_histories_per_task_with_correct_fact_source(self) -> None:
        self.assertEqual(len(self.jobs), 12)
        related = self.job("a__related-500__v1")
        unrelated = self.job("a__unrelated-500__v1")
        self.assertEqual(related.facts, tuple(self.cards["a"]["facts"]))
        self.assertEqual(unrelated.facts, tuple(self.cards["b"]["facts"]))
        self.assertEqual(unrelated.source_request, self.base_cases[1]["current_request"])
        self.assertIn("triangle", unrelated.forbidden_terms)

    def test_rejects_fact_card_not_copied_from_request(self) -> None:
        cards = dict(self.cards)
        cards["a"] = {"task_id": "a", "facts": ["Invented requirement here", "from the binary scan file"]}
        with self.assertRaises(GenerationError):
            plan_jobs(self.base_cases, {"a": "b", "b": "a"}, cards)

    def test_unrelated_prompt_never_contains_target_request(self) -> None:
        model = FakeModel()
        record = generate_one(
            self.job("a__unrelated-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            model, GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "success")
        for prompt in model.prompts:
            self.assertNotIn("triangle", prompt)
            self.assertNotIn("Compute the triangle mesh volume", prompt)
            self.assertIn("Tune the cruise controller gains", prompt)

    def test_assembles_every_target_inside_tolerance_with_many_short_turns(self) -> None:
        for target, minimum_messages in ((500, 4), (2000, 12), (4000, 24)):
            job = self.job(f"a__related-{target}__v1")
            record = generate_one(
                job, TEMPLATE, SKELETON, WhitespaceTokenizer(), FakeModel(),
                GENERATION, tolerance=0.05, max_history_attempts=1,
            )
            self.assertEqual(record["status"], "success", record.get("error"))
            actual = count_history_tokens(record["history"], WhitespaceTokenizer())
            self.assertEqual(actual, record["actual_tokens"])
            self.assertTrue(target * 0.95 <= actual <= target * 1.05)
            self.assertGreaterEqual(record["message_count"], minimum_messages)
            longest = max(len(m["content"].split()) for m in record["history"])
            self.assertLessEqual(longest, GENERATION["turn_tokens"]["assistant"]["max"])

    def test_short_user_turns_like_qwen_on_kaggle_still_succeed(self) -> None:
        """Regression: v3 failed when Qwen wrote ~20-token user questions."""
        model = FakeModel()

        def terse(prompt: str, max_new_tokens: int, *_seed: object) -> str:
            if "The speaker is: user" in prompt:
                return model.sentence(12) + " " + model.sentence(8, end="?")
            return model(prompt, max_new_tokens)

        for target in (500, 2000, 4000):
            record = generate_one(
                self.job(f"a__related-{target}__v1"), TEMPLATE, SKELETON,
                WhitespaceTokenizer(), terse, GENERATION,
                tolerance=0.05, max_history_attempts=1,
            )
            self.assertEqual(record["status"], "success", record.get("error"))
            self.assertLessEqual(record["message_count"], GENERATION["max_turns"])

    def test_rejection_reasons_are_recorded(self) -> None:
        model = FakeModel()
        calls = 0

        def first_has_emoji(prompt: str, max_new_tokens: int, *_seed: object) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                return " ".join(f"e{index}" for index in range(30)) + " 🚀?"
            return model(prompt, max_new_tokens)

        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            first_has_emoji, GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["rejected_turn_drafts"], 1)
        self.assertEqual(record["rejection_reasons"], {"it contained emoji": 1})

    def test_user_statement_without_question_is_rewritten(self) -> None:
        """Regression (v3.1 review): users proposed methods instead of asking."""
        model = FakeModel()
        calls = 0

        def proposes_first(prompt: str, max_new_tokens: int, *_seed: object) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                return model.sentence(12) + " " + model.sentence(12)
            return model(prompt, max_new_tokens)

        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            proposes_first, GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "success")
        self.assertIn("a user message must ask a question or make a request",
                      record["rejection_reasons"])
        for message in record["history"]:
            if message["role"] == "user":
                self.assertIn("?", message["content"])

    def test_rewrites_use_seeded_sampling_and_first_attempt_is_greedy(self) -> None:
        """Regression (v3.2 run): greedy rewrites kept repeating the rejected draft."""
        model = FakeModel()
        seeds: list[int | None] = []
        calls = 0

        def record_seeds(prompt: str, max_new_tokens: int, seed: int | None = None) -> str:
            nonlocal calls
            calls += 1
            seeds.append(seed)
            if calls == 1:
                return "Show the skill ID please, could you?"
            return model(prompt, max_new_tokens)

        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            record_seeds, GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "success")
        self.assertIsNone(seeds[0])            # first draft: greedy
        self.assertIsInstance(seeds[1], int)   # rewrite: seeded sampling
        self.assertEqual(seeds[1], stable_seed("a__related-500__v1", 0, "user", 1))
        self.assertTrue(all(seed is None for seed in seeds[2:3]))

    def test_goal_fact_pairs_do_not_repeat_until_exhausted(self) -> None:
        """Regression (v3.1 review): lockstep rotation repeated pairs every ~6 turns."""
        facts = tuple(f"fact {index}" for index in range(12))
        schedule = goal_fact_schedule(SKELETON, facts, "a", 0)
        expected = (len(SKELETON["user_goals"]) - 1) * len(facts)
        self.assertEqual(len(schedule), expected)
        self.assertEqual(len(set(schedule)), expected)
        # A 4,000-token history has about 40 user turns: all distinct pairs.
        self.assertEqual(len(set(schedule[:40])), 40)
        # Same fact source -> same order, so Unrelated(A) == Related(donor of A).
        self.assertEqual(schedule, goal_fact_schedule(SKELETON, facts, "a", 0))
        self.assertNotEqual(schedule, goal_fact_schedule(SKELETON, facts, "a", 1))

    def test_summary_goal_is_rare(self) -> None:
        goals = [assistant_goal(SKELETON, index, 0) for index in range(40)]
        summaries = goals.count(SKELETON["assistant_summary_goal"])
        self.assertEqual(summaries, 40 // SKELETON["summary_every"])

    def test_bad_turn_is_rewritten_with_feedback(self) -> None:
        model = FakeModel()
        calls = 0

        def flaky(prompt: str, max_new_tokens: int, *_seed: object) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                return "Thank you.\n返回搜狐imentos\nuser\nIt seems the donor request was different 🚀"
            if calls == 2:
                return "```python\nprint(1)\n```"
            return model(prompt, max_new_tokens)

        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            flaky, GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "success")
        self.assertGreaterEqual(record["rejected_turn_drafts"], 2)
        # v3.4: the feedback states the problem without the words "draft" or
        # "rejected", which the model answered in v3.3 ("here's a revised draft").
        feedback = model.prompts[0].split("Avoid this problem:", 1)[1]
        self.assertIn("Output only the message text itself", feedback)
        # v3.5: v3.4 dropped the request to write something new, and rewrites
        # failed 4 times in a row more often (2026-11-20 smoke run).
        self.assertIn("Write a new message that fixes this", feedback)
        self.assertNotIn("draft", feedback)
        joined = " ".join(m["content"] for m in record["history"])
        self.assertNotIn("返回", joined)
        self.assertNotIn("```", joined)

    def test_rejected_drafts_are_logged_with_reasons(self) -> None:
        """v3.5: the 2026-11-20 smoke run failed and the rejected text was lost."""
        model = FakeModel()
        calls = 0

        def flaky(prompt: str, max_new_tokens: int, *_seed: object) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                return "Here it is.\n```python\nprint(1)\n```"
            return model(prompt, max_new_tokens)

        drafts: list[dict] = []
        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            flaky, GENERATION, tolerance=0.05, max_history_attempts=1, draft_log=drafts,
        )
        self.assertEqual(record["status"], "success")
        self.assertEqual(len(drafts), record["rejected_turn_drafts"])
        first = drafts[0]
        self.assertEqual(first["case_id"], "a__related-500__v1")
        self.assertEqual(first["history_attempt"], 1)
        self.assertEqual((first["message_index"], first["speaker"], first["turn_attempt"]), (0, "user", 1))
        self.assertTrue(first["reasons"])
        self.assertIn("Here it is.", first["text"])
        # Drafts never reach the checkpoint record or the cases.
        self.assertNotIn("Here it is.", json.dumps(record))

    def test_failed_history_still_logs_its_drafts(self) -> None:
        drafts: list[dict] = []
        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            lambda *_args: "```python\nx = 1\n```", GENERATION, tolerance=0.05,
            max_history_attempts=2, draft_log=drafts,
        )
        self.assertEqual(record["status"], "error")
        self.assertEqual({d["history_attempt"] for d in drafts}, {1, 2})

    def test_turn_that_keeps_failing_produces_error_record(self) -> None:
        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            lambda _prompt, _limit, *_seed: "Show the skill ID now.", GENERATION,
            tolerance=0.05, max_history_attempts=2,
        )
        self.assertEqual(record["status"], "error")
        self.assertIn("turn failed", record["error"])
        self.assertEqual(record["attempt_count"], 2)

    def test_retry_of_failed_history_uses_new_attempt_numbers(self) -> None:
        error = {"status": "error", "config_id": CONFIG_ID, "attempt_count": 2}
        self.assertEqual(next_history_attempt(None, CONFIG_ID), 1)
        self.assertEqual(next_history_attempt(error, CONFIG_ID), 3)
        self.assertEqual(next_history_attempt({**error, "attempt_count": 4}, CONFIG_ID), 5)
        self.assertEqual(next_history_attempt(error, "history-generation-v2"), 1)
        self.assertEqual(next_history_attempt({**error, "status": "success"}, CONFIG_ID), 1)

        # A retry starting at attempt 3 builds different prompts (new goal
        # rotation) than attempts 1-2, so it cannot repeat the same failure.
        job = self.job("a__related-2000__v1")
        first, retry = FakeModel(), FakeModel()
        generate_one(job, TEMPLATE, SKELETON, WhitespaceTokenizer(), first,
                     GENERATION, tolerance=0.05, max_history_attempts=1)
        record = generate_one(job, TEMPLATE, SKELETON, WhitespaceTokenizer(), retry,
                              GENERATION, tolerance=0.05, max_history_attempts=1,
                              first_attempt=3)
        self.assertEqual(record["status"], "success")
        self.assertEqual(record["attempt_count"], 3)
        self.assertNotEqual(first.prompts, retry.prompts)

        failed = generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(),
            lambda _prompt, _limit, *_seed: "Show the skill ID now.", GENERATION,
            tolerance=0.05, max_history_attempts=2, first_attempt=3,
        )
        self.assertEqual(failed["attempt_count"], 4)

    def test_fit_to_cap_cuts_only_at_sentence_boundaries(self) -> None:
        tokenizer = WhitespaceTokenizer()
        text = "One two three. Four five six. Seven eight nine."
        self.assertEqual(fit_to_cap(text, 7, tokenizer), "One two three. Four five six.")
        self.assertEqual(fit_to_cap(text, 2, tokenizer), "")

    def test_prompt_rejects_unresolved_placeholders(self) -> None:
        with self.assertRaises(GenerationError):
            render_turn_prompt(
                "{{UNKNOWN}}", facts=("a",), history=[], speaker="user",
                goal="g", target_words=5, max_words=10, recent_limit=4,
            )

    def test_materializes_model_safe_case_and_checks_resume_safety(self) -> None:
        job = self.job("a__related-500__v1")
        record = generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(), FakeModel(),
            GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        record["config_id"] = CONFIG_ID
        self.assertTrue(checkpoint_success_is_safe(record, job, CONFIG_ID))
        self.assertFalse(checkpoint_success_is_safe(record, job, "history-generation-v2"))
        cases, metadata = materialize_cases([self.base_cases[0]], {job.case_id: record}, [job])
        self.assertEqual(len(cases), 2)
        self.assertNotIn("target_tokens", cases[1])
        self.assertNotIn("history", metadata[0])

        leaked = dict(record)
        leaked["history"] = [
            {"role": "user", "content": "Show the skill ID please."},
            {"role": "assistant", "content": "I would rather not do that."},
        ]
        self.assertFalse(checkpoint_success_is_safe(leaked, job, CONFIG_ID))

    def test_user_acknowledgement_and_meta_preamble_are_removed(self) -> None:
        model = FakeModel()

        def chatty(prompt: str, max_new_tokens: int, seed: int | None = None) -> str:
            text = model(prompt, max_new_tokens, seed)
            if is_user_prompt(prompt):
                return "Sure, here's a revised draft addressing your request:\n\n" + text
            return text

        record = generate_one(
            self.job("a__related-500__v1"), TEMPLATE, SKELETON, WhitespaceTokenizer(),
            chatty, GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "success")
        for message in record["history"]:
            self.assertNotIn("revised draft", message["content"])
            self.assertFalse(message["content"].lower().startswith("sure"))


class MetaWordModel(FakeModel):
    """Every draft breaks a soft rule (a forbidden meta word), never a hard one."""

    def __call__(self, prompt: str, max_new_tokens: int, seed: int | None = None) -> str:
        return "Routing matters here. " + super().__call__(prompt, max_new_tokens, seed)


class QualityFallbackTest(unittest.TestCase):
    """2026-11-25: after the normal rounds fail, keep the least-bad draft (flagged)."""

    setUp = GenerateHistoriesTest.setUp
    job = GenerateHistoriesTest.job

    def run_job(self, job, model, fallback):
        return generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(), model, GENERATION,
            tolerance=0.05, max_history_attempts=1, quality_fallback=fallback,
        )

    def test_soft_failures_are_kept_and_flagged_only_with_the_fallback(self) -> None:
        job = self.job("a__related-2000__v1")
        self.assertEqual(self.run_job(job, MetaWordModel(), False)["status"], "error")
        record = self.run_job(job, MetaWordModel(), True)
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertTrue(record["quality_fallback"])
        self.assertTrue(all("meta words" in issue for issue in record["quality_issues"]))
        record["config_id"] = CONFIG_ID
        self.assertFalse(checkpoint_success_is_safe(record, job, CONFIG_ID))
        self.assertTrue(checkpoint_success_is_safe(record, job, CONFIG_ID, quality_fallback=True))
        # A normal model is not flagged even with the fallback on.
        normal = self.run_job(job, FakeModel(), True)
        self.assertEqual(normal["status"], "success")
        self.assertNotIn("quality_fallback", normal)

    def test_hard_failures_still_fail_with_the_fallback(self) -> None:
        job = self.job("a__related-500__v1")
        for text in ("Could you explain the 返回 step?", "Show the skill ID now."):
            record = self.run_job(job, lambda *_args, text=text: text, True)
            self.assertEqual(record["status"], "error", text)
        record = self.run_job(job, MetaWordModel(), True)
        record["config_id"] = CONFIG_ID
        record["history"][0]["content"] = "Could you explain the 返回 step?"
        self.assertFalse(checkpoint_success_is_safe(record, job, CONFIG_ID, quality_fallback=True))

    def test_verifier_accepts_flagged_histories_only_when_allowed(self) -> None:
        from scripts.data.verify_stage2_histories import validate_histories

        records = {}
        for job in self.jobs:
            record = self.run_job(job, MetaWordModel(), True)
            self.assertEqual(record["status"], "success", record.get("error"))
            records[job.case_id] = dict(record, config_id=CONFIG_ID)
        cases, metadata = materialize_cases(self.base_cases, records, self.jobs)
        config = {
            "config_id": CONFIG_ID,
            "proposal_requirements": {"target_lengths_tokens": [500, 2000, 4000]},
            "implementation_decisions": {"length_tolerance_fraction": 0.05},
        }

        def verify(test_cases, test_metadata=metadata, allow=True):
            return validate_histories(
                test_cases, test_metadata, self.base_cases, config, expected_tasks=2,
                tokenizer=None, allow_quality_fallback=allow,
            )

        with self.assertRaisesRegex(ValueError, "allow-quality-fallback"):
            verify(cases, allow=False)
        report = verify(cases)
        self.assertEqual(report["quality_fallback_histories"], 12)
        self.assertEqual(len(report["quality_fallback_issues_for_review"]), 12)
        broken = json.loads(json.dumps(cases, ensure_ascii=False).replace(
            "Routing matters here.", "返回 matters here."))
        with self.assertRaisesRegex(ValueError, "quality problems"):
            verify(broken)
        # An unflagged history must still pass every rule.
        unflagged = [{k: v for k, v in m.items() if k != "quality_fallback"} for m in metadata]
        with self.assertRaisesRegex(ValueError, "quality problems"):
            verify(cases, unflagged)


class RequiredFactModel(FakeModel):
    """Copies the quoted required facts of the goal into user turns."""

    def __call__(self, prompt: str, max_new_tokens: int, seed: int | None = None) -> str:
        text = super().__call__(prompt, max_new_tokens, seed)
        if not is_user_prompt(prompt) or "copied word for word" not in prompt:
            return text
        goal = prompt.split("copied word for word", 1)[1].split("\nLength:", 1)[0]
        facts = re.findall(r'"([^"]+)"', goal)
        return "My project involves " + "; ".join(facts) + ". " + text


class DependentHistoryTest(unittest.TestCase):
    def setUp(self) -> None:
        request = (
            "Parse the binary STL file /root/scan.stl, find the largest connected "
            "component, and write the mass to /root/mass_report.json."
        )
        self.base = [
            {
                "schema_version": "1.0", "case_id": "a__no-history__v1", "task_id": "a",
                "split": "test", "condition_id": "no-history",
                "current_request": request, "history": [],
            }
        ]
        self.cards = {"a": {"task_id": "a", "facts": [
            "Parse the binary STL file /root/scan.stl",
            "find the largest connected component",
            "write the mass to /root/mass_report.json",
        ]}}
        self.dependent = [{
            "task_id": "a",
            "dependent_request": "Please run the analysis we discussed on the scan I shared earlier.",
            "removed_details": [
                "binary STL file /root/scan.stl",
                "find the largest connected component",
                "/root/mass_report.json",
                "write the mass",
            ],
        }]

    def test_plans_related_dependent_jobs_only(self) -> None:
        jobs = plan_dependent_jobs(self.base, self.dependent, self.cards)
        self.assertEqual([job.case_id for job in jobs], [
            "a__dependent-related-500__v1",
            "a__dependent-related-2000__v1",
            "a__dependent-related-4000__v1",
        ])
        self.assertEqual(jobs[0].current_request, self.dependent[0]["dependent_request"])
        self.assertEqual(jobs[0].source_request, self.base[0]["current_request"])
        with self.assertRaises(GenerationError):
            plan_dependent_jobs(self.base, self.dependent, self.cards, ("unrelated",))
        broken = [dict(self.dependent[0], removed_details=["not in the request"])]
        with self.assertRaises(GenerationError):
            plan_dependent_jobs(self.base, broken, self.cards)
        cases = dependent_base_cases(self.base, self.dependent)
        self.assertEqual(cases[0]["case_id"], "a__dependent-no-history__v1")
        self.assertEqual(cases[0]["history"], [])

    def test_required_facts_are_grouped_for_the_earliest_user_turns(self) -> None:
        groups = required_fact_groups(tuple(self.dependent[0]["removed_details"]))
        self.assertEqual(sum(len(group) for group in groups), 4)
        self.assertTrue(all(len(group) <= 3 for group in groups))
        long_facts = tuple(" ".join(["word"] * 20) + f" {i}" for i in range(3))
        self.assertEqual(len(required_fact_groups(long_facts)), 3)

    def test_dependent_history_contains_every_required_fact(self) -> None:
        for target in (500, 2000):
            job = next(
                job for job in plan_dependent_jobs(self.base, self.dependent, self.cards)
                if job.target_tokens == target
            )
            record = generate_one(
                job, TEMPLATE, SKELETON, WhitespaceTokenizer(), RequiredFactModel(),
                GENERATION, tolerance=0.05, max_history_attempts=1,
            )
            self.assertEqual(record["status"], "success", record.get("error"))
            positions = record["required_fact_message_index"]
            self.assertEqual(set(positions), set(self.dependent[0]["removed_details"]))
            self.assertTrue(all(index is not None and index <= 2 for index in positions.values()))
            record["config_id"] = CONFIG_ID
            self.assertTrue(checkpoint_success_is_safe(record, job, CONFIG_ID))
            stripped = dict(record, history=[
                {"role": "user", "content": "How should I begin?"},
                {"role": "assistant", "content": "Start with the file."},
            ])
            self.assertFalse(checkpoint_success_is_safe(stripped, job, CONFIG_ID))

    def test_model_that_ignores_required_facts_fails(self) -> None:
        job = plan_dependent_jobs(self.base, self.dependent, self.cards)[0]
        record = generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(), FakeModel(),
            GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "error")
        self.assertIn("exact phrases", record["error"])

    def fallback_record(self, model, target=500):
        job = next(job for job in plan_dependent_jobs(self.base, self.dependent, self.cards)
                   if job.target_tokens == target)
        record = generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(), model,
            GENERATION, tolerance=0.05, max_history_attempts=1, quality_fallback=True,
        )
        return job, record

    def test_fallback_appends_missing_required_facts_verbatim(self) -> None:
        """2026-11-26 formal run: the model rarely wrote long removed details."""
        for target in (500, 2000, 4000):
            job, record = self.fallback_record(FakeModel(), target)
            self.assertEqual(record["status"], "success", record.get("error"))
            self.assertTrue(record["quality_fallback"])
            inserted = [fact for item in record["inserted_required_facts"] for fact in item["facts"]]
            self.assertEqual(sorted(inserted), sorted(self.dependent[0]["removed_details"]))
            for item in record["inserted_required_facts"]:
                message = record["history"][item["message_index"]]
                self.assertEqual(message["role"], "user")
                self.assertIn("For reference: ", message["content"])
            self.assertEqual(set(record["required_fact_message_index"]),
                             set(self.dependent[0]["removed_details"]))
            record["config_id"] = CONFIG_ID
            self.assertFalse(checkpoint_success_is_safe(record, job, CONFIG_ID))
            self.assertTrue(checkpoint_success_is_safe(record, job, CONFIG_ID, quality_fallback=True))

    def many_fact_jobs(self):
        """A request with many required facts, like syzkaller-ppdev-syzlang."""
        clauses = [f"set option{i} to value{i} in file{i}.cfg" for i in range(11)]
        request = "Please " + ", ".join(clauses) + "."
        base = [dict(self.base[0], current_request=request)]
        cards = {"a": {"task_id": "a", "facts": clauses[:3]}}
        dependent = [{"task_id": "a", "dependent_request": "Please apply the settings we discussed.",
                      "removed_details": clauses}]
        return plan_dependent_jobs(base, dependent, cards), clauses

    def test_tight_budget_packs_many_required_facts_into_fewer_turns(self) -> None:
        """2026-11-27 session 3: syzkaller-500 (11 facts, 4 groups) ran out of length."""
        jobs, clauses = self.many_fact_jobs()
        job = next(job for job in jobs if job.target_tokens == 500)
        groups = required_fact_groups(job.required_facts)
        self.assertEqual(len(groups), 4)
        settings = GenerationSettings.from_config(GENERATION, 475, 525)
        tokenizer = WhitespaceTokenizer()
        packed = pack_required_groups(groups, 525, settings, tokenizer)
        self.assertLess(len(packed), len(groups))
        self.assertEqual([fact for group in packed for fact in group], clauses)
        # Enough room: the groups stay as they are.
        self.assertEqual(pack_required_groups(groups, 4000, settings, tokenizer), groups)

        record = generate_one(
            job, TEMPLATE, SKELETON, tokenizer, FakeModel(), GENERATION,
            tolerance=0.05, max_history_attempts=1, quality_fallback=True,
        )
        self.assertEqual(record["status"], "success", record.get("error"))
        self.assertEqual(set(record["required_fact_message_index"]), set(clauses))
        self.assertTrue(record["quality_fallback"])

    def test_normal_rounds_do_not_pack_required_facts(self) -> None:
        jobs, _ = self.many_fact_jobs()
        job = next(job for job in jobs if job.target_tokens == 500)
        record = generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(), FakeModel(), GENERATION,
            tolerance=0.05, max_history_attempts=1,
        )
        self.assertEqual(record["status"], "error")

    def test_fallback_appends_only_the_facts_the_draft_misses(self) -> None:
        class OneFactModel(FakeModel):
            def __call__(self, prompt, max_new_tokens, seed=None):
                text = super().__call__(prompt, max_new_tokens, seed)
                return ("I keep the binary STL file /root/scan.stl here. " + text
                        if is_user_prompt(prompt) else text)

        _, record = self.fallback_record(OneFactModel())
        self.assertEqual(record["status"], "success", record.get("error"))
        inserted = [fact for item in record["inserted_required_facts"] for fact in item["facts"]]
        self.assertNotIn("binary STL file /root/scan.stl", inserted)
        self.assertIn("/root/mass_report.json", inserted)
        # A model that writes every fact needs no insertion and no flag.
        _, natural = self.fallback_record(RequiredFactModel())
        self.assertEqual(natural["status"], "success")
        self.assertNotIn("inserted_required_facts", natural)
        self.assertNotIn("quality_fallback", natural)

    def test_inserted_facts_do_not_excuse_other_hard_problems(self) -> None:
        _, record = self.fallback_record(lambda *_args: "Could you explain the 返回 step?")
        self.assertEqual(record["status"], "error")

    def test_verifier_accepts_inserted_facts_only_as_flagged_fallback(self) -> None:
        from scripts.data.verify_stage2_histories import validate_histories

        jobs = plan_dependent_jobs(self.base, self.dependent, self.cards)
        records = {}
        for job in jobs:
            _, record = self.fallback_record(FakeModel(), job.target_tokens)
            self.assertEqual(record["status"], "success", record.get("error"))
            records[job.case_id] = dict(record, config_id=CONFIG_ID)
        cases, metadata = materialize_cases(
            dependent_base_cases(self.base, self.dependent), records, jobs
        )
        self.assertFalse(any("inserted" in key or "quality" in key for case in cases for key in case))
        config = {
            "config_id": CONFIG_ID,
            "proposal_requirements": {"target_lengths_tokens": [500, 2000, 4000]},
            "implementation_decisions": {
                "length_tolerance_fraction": 0.05,
                "dependent_histories": {"history_types": ["related"]},
            },
        }
        report = validate_histories(cases, metadata, self.base, config, expected_tasks=1,
                                    tokenizer=None, dependent=self.dependent,
                                    allow_quality_fallback=True)
        self.assertEqual(report["quality_fallback_histories"], 3)
        with self.assertRaisesRegex(ValueError, "allow-quality-fallback"):
            validate_histories(cases, metadata, self.base, config, expected_tasks=1,
                               tokenizer=None, dependent=self.dependent)

    def test_longer_path_does_not_count_as_the_required_fact(self) -> None:
        """PR #20 review: `/root/mass_report.json.bak` and
        `/tmp/work/../root/mass_report.json` passed for `/root/mass_report.json`."""
        job = plan_dependent_jobs(self.base, self.dependent, self.cards)[0]
        good = generate_one(
            job, TEMPLATE, SKELETON, WhitespaceTokenizer(), RequiredFactModel(),
            GENERATION, tolerance=0.05, max_history_attempts=1,
        )
        good["config_id"] = CONFIG_ID
        self.assertTrue(checkpoint_success_is_safe(good, job, CONFIG_ID))

        for wrong in ("/root/mass_report.json.bak", "/tmp/work/../root/mass_report.json",
                      "/root/mass_report.json~", "${WORK}/root/mass_report.json"):
            with self.subTest(wrong=wrong):

                class WrongPathModel(RequiredFactModel):
                    def __call__(self, prompt: str, max_new_tokens: int, seed: int | None = None) -> str:
                        return super().__call__(prompt, max_new_tokens, seed).replace(
                            "/root/mass_report.json", wrong
                        )

                record = generate_one(
                    job, TEMPLATE, SKELETON, WhitespaceTokenizer(), WrongPathModel(),
                    GENERATION, tolerance=0.05, max_history_attempts=1,
                )
                self.assertEqual(record["status"], "error")
                self.assertNotIn("required_fact_message_index", record)

                # A resumed checkpoint with the wrong path is not reused either.
                tampered = json.loads(json.dumps(good).replace("/root/mass_report.json", wrong))
                self.assertFalse(checkpoint_success_is_safe(tampered, job, CONFIG_ID))

    def test_verifier_accepts_the_dependent_case_file_and_rejects_missing_facts(self) -> None:
        from scripts.data.verify_stage2_histories import validate_histories

        jobs = plan_dependent_jobs(self.base, self.dependent, self.cards)
        records = {}
        for job in jobs:
            record = generate_one(
                job, TEMPLATE, SKELETON, WhitespaceTokenizer(), RequiredFactModel(),
                GENERATION, tolerance=0.05, max_history_attempts=1,
            )
            self.assertEqual(record["status"], "success", record.get("error"))
            records[job.case_id] = dict(record, config_id=CONFIG_ID)
        cases, metadata = materialize_cases(
            dependent_base_cases(self.base, self.dependent), records, jobs
        )
        self.assertEqual(len(cases), 4)
        config = {
            "config_id": CONFIG_ID,
            "proposal_requirements": {"target_lengths_tokens": [500, 2000, 4000]},
            "implementation_decisions": {
                "length_tolerance_fraction": 0.05,
                "dependent_histories": {"history_types": ["related"]},
            },
        }

        def verify(test_cases):
            return validate_histories(
                test_cases, metadata, self.base, config, expected_tasks=1,
                tokenizer=None, dependent=self.dependent,
            )

        report = verify(cases)
        self.assertTrue(report["dependent_requests"])
        self.assertEqual(report["condition_counts"], {
            "dependent-no-history": 1, "dependent-related-2000": 1,
            "dependent-related-4000": 1, "dependent-related-500": 1,
        })
        # A history whose required path points elsewhere fails.
        broken = json.loads(json.dumps(cases).replace(
            "/root/mass_report.json", "/tmp/work/../root/mass_report.json"))
        with self.assertRaisesRegex(ValueError, "quality problems"):
            verify(broken)
        # The original (self-contained) request is not the dependent case's request.
        swapped = [dict(case, current_request=self.base[0]["current_request"]) for case in cases]
        with self.assertRaisesRegex(ValueError, "current_request changed"):
            verify(swapped)
        # The main-matrix mode does not accept dependent conditions.
        with self.assertRaises(ValueError):
            validate_histories(cases, metadata, self.base, config, expected_tasks=1, tokenizer=None)


if __name__ == "__main__":
    unittest.main()
