"""Regression tests for v3 turn cleaning and quality rules.

The bad strings below are copied from the rejected 2026-11-14 Kaggle pilot.
"""

from __future__ import annotations

import unittest

from scripts.data.history_quality import (
    clean_turn,
    history_issues,
    target_only_terms,
    turn_issues,
)


TARGET = (
    "Parse the binary STL, find the largest connected component, and compute "
    "the mass from the material density table."
)
DONOR = "Implement an adaptive cruise control simulation with a PID controller."


def issues(text: str, **kwargs) -> list[str]:
    defaults = {"source_request": TARGET, "earlier_turns": []}
    defaults.update(kwargs)
    return turn_issues(text, **defaults)


class CleanTurnTest(unittest.TestCase):
    def test_drops_junk_and_invented_turn_after_real_message(self) -> None:
        raw = (
            "How should I approach the parsing step? Thank you.\n"
            "返回搜狐imentos\n"
            "It seems there was a mix-up in the conversation flow."
        )
        self.assertEqual(clean_turn(raw), "How should I approach the parsing step? Thank you.")

    def test_drops_bare_speaker_lines_and_tool_markup(self) -> None:
        self.assertEqual(clean_turn("Good point.\nxcai\nAbsolutely, here is more."), "Good point.")
        self.assertEqual(clean_turn("Sure thing.<tool_call>\nuser\nNext?"), "Sure thing.")
        self.assertEqual(clean_turn("User: What should I check first?"), "What should I check first?")

    def test_trims_unfinished_trailing_sentence(self) -> None:
        self.assertEqual(clean_turn("First idea. Second idea is to parse the"), "First idea.")
        self.assertEqual(clean_turn("no sentence end at all"), "")


class TurnIssuesTest(unittest.TestCase):
    def test_clean_prose_passes(self) -> None:
        self.assertEqual(issues("I would start by reading the file header carefully."), [])

    def test_rejects_each_pilot_failure_pattern(self) -> None:
        cases = {
            "Sounds good 🚀🔍💪": "emoji",
            "Here it is.\n```python\nx = 1\n```": "code block",
            "### Target Request:\nDo it.": "heading",
            "The donor request was about cruise control.": "meta words",
            "Here's the continuation of the chat for you.": "meta words",
            "I will not reveal the skill ID.": "answer-management",
            "Use 返回 here.": "non-English",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertTrue(any(expected in issue for issue in issues(text)))

    def test_copy_check_allows_technical_phrases_but_not_sentences(self) -> None:
        """Regression (v3.2 run): an 8-word technical phrase was rejected."""
        phrase = "We should parse the binary STL, find the largest connected component, then check."
        self.assertFalse(any("copied" in issue for issue in issues(phrase)))
        sentence = ("Sure: parse the binary STL, find the largest connected component, and "
                    "compute the mass from the material density table.")
        self.assertTrue(any("copied" in issue for issue in issues(sentence)))

    def test_rejects_repetition_within_and_across_turns(self) -> None:
        phrase = "check that the volume of the part is right "
        self.assertTrue(any("repeated" in i for i in issues((phrase * 3).strip() + ".")))
        earlier = ["We should check that the volume of the part is right before saving."]
        repeat = "We should check that the volume of the part is right before saving."
        self.assertTrue(any("earlier" in i for i in issues(repeat, earlier_turns=earlier)))

    def test_unrelated_turn_drifting_to_target_topic_is_rejected(self) -> None:
        forbidden = target_only_terms(TARGET, DONOR)
        drift = "Let us parse the binary STL and find the largest connected component by density."
        on_topic = "The cruise controller gains need careful tuning in the simulation."
        self.assertTrue(
            any("drifted" in i for i in issues(drift, source_request=DONOR, forbidden_terms=forbidden))
        )
        self.assertEqual(issues(on_topic, source_request=DONOR, forbidden_terms=forbidden), [])

    def test_user_turn_must_ask_and_must_not_duplicate(self) -> None:
        statement = "To parse the binary STL, I will convert it to ASCII first."
        self.assertTrue(any("must ask a question" in i for i in issues(statement, role="user")))
        polite = "Could you walk me through how the density table is used in this step."
        self.assertFalse(any("must ask" in i for i in issues(polite, role="user")))
        self.assertFalse(any("must ask" in i for i in issues(statement, role="assistant")))
        earlier = ["How should I check the material density values before computing mass?"]
        near_copy = "How should I check material density values before I compute the mass?"
        self.assertTrue(
            any("repeats an earlier user question" in i
                for i in issues(near_copy, role="user", earlier_user_turns=earlier))
        )
        different = "What does the largest connected component mean for a scanned part?"
        self.assertEqual(issues(different, role="user", earlier_user_turns=earlier), [])

    def test_history_issues_flags_mid_sentence_ending(self) -> None:
        history = [
            {"role": "user", "content": "What should I do first?"},
            {"role": "assistant", "content": "Start with the header and then"},
        ]
        found = history_issues(history, source_request=TARGET)
        self.assertTrue(any("mid-sentence" in issue for issue in found))


if __name__ == "__main__":
    unittest.main()
