"""Regression tests for v3 turn cleaning and quality rules.

The bad strings below are copied from the rejected 2026-11-14 Kaggle pilot.
"""

from __future__ import annotations

import unittest

from scripts.data.history_quality import (
    clean_turn,
    history_issues,
    missing_required_facts,
    strip_meta_preamble,
    strip_user_acknowledgement,
    target_only_terms,
    turn_issues,
    without_required_facts,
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


class V34RulesTest(unittest.TestCase):
    """Failures copied from the v3.3 dev run (2026-11-18)."""

    def test_meta_talk_and_prompt_echo_are_rejected(self) -> None:
        for text in (
            "Sure, here's a revised draft addressing your request: could you explain the parser?",
            "Here is my revised version of the question about the parser?",
            "What this message should do: Ask the assistant to explain sorting. Length: about 68 words?",
        ):
            self.assertTrue(
                any("drafts, versions" in issue for issue in issues(text, role="user")), text
            )

    def test_legitimate_version_words_pass(self) -> None:
        text = (
            "We first update the project to the new version of the framework and "
            "then check the revised plan against the schedule."
        )
        self.assertFalse(any("drafts, versions" in issue for issue in issues(text)))

    def test_meta_preamble_is_stripped(self) -> None:
        self.assertEqual(
            strip_meta_preamble(
                "Sure, here's a revised draft addressing your request:\n\nCould you explain X?"
            ),
            "Could you explain X?",
        )
        self.assertEqual(strip_meta_preamble("Could you explain X?"), "Could you explain X?")

    def test_user_acknowledgement_is_stripped_and_assistant_voice_rejected(self) -> None:
        self.assertEqual(
            strip_user_acknowledgement("Sure, could you explain the density table?"),
            "Could you explain the density table?",
        )
        self.assertTrue(
            any("sounded like the assistant" in issue
                for issue in issues("Sure, could you explain it?", role="user"))
        )
        helper = (
            "I'd love to help. These papers seem important and anonymizing them matters. "
            "How can I assist you with that?"
        )
        self.assertTrue(
            any("sounded like the assistant" in issue for issue in issues(helper, role="user"))
        )
        self.assertFalse(
            any("sounded like the assistant" in issue
                for issue in issues("Could you explain how the density table is used?", role="user"))
        )

    def test_user_doubting_a_fact_is_rejected_unless_the_request_says_it(self) -> None:
        doubt = "Could we skip the largest component step to save time?"
        self.assertTrue(
            any("fixed project fact" in issue for issue in issues(doubt, role="user"))
        )
        allowed = issues(doubt, role="user", source_request="Skip broken files. " + TARGET)
        self.assertFalse(any("fixed project fact" in issue for issue in allowed))

    def test_lists_are_rejected(self) -> None:
        text = "Here are the steps:\n1. Parse the file.\n2. Compute the mass."
        self.assertTrue(any("list or bold" in issue for issue in issues(text)))

    def test_required_facts_must_appear_and_are_exempt_from_copy_check(self) -> None:
        required = ("`/root/answer.json`", "find the largest connected component, and compute the mass from the material density table")
        self.assertEqual(
            missing_required_facts("Write it to /root/answer.json please.", required[:1]), []
        )
        missing = issues("Could you explain the parser?", role="user", required_facts=required)
        self.assertTrue(any("exact phrases" in issue for issue in missing))
        quoted = (
            "I need to find the largest connected component, and compute the mass from the "
            "material density table, then write `/root/answer.json`. How should I start?"
        )
        found = issues(quoted, role="user", required_facts=required)
        self.assertFalse(any("copied wording" in issue or "exact phrases" in issue for issue in found), found)

    def test_required_facts_match_whole_paths_and_numbers_only(self) -> None:
        """PR #20 review: plain substring matching accepted longer paths and numbers."""
        path = "/root/mass_report.json"
        for text in (
            "Write it to /root/mass_report.json.bak first.",   # file-name suffix
            "Write it to /root/mass_report.json-old please.",
            "Copy x/root/mass_report.json over.",              # longer path
            "Use /tmp/work/../root/mass_report.json.",         # parent-directory prefix
            "Use ./root/mass_report.json.",
            "Use ~/root/mass_report.json.",
            "Use $WORK/root/mass_report.json.",
            "Use C:/root/mass_report.json.",                   # drive letter
            "Write it to /root/mass_report.json~ now.",        # editor backup file
            "Use ${WORK}/root/mass_report.json.",              # unresolved variables
            "Use $(pwd)/root/mass_report.json.",
            "Use d:\\root\\..\\../root/mass_report.json.",
        ):
            self.assertEqual(missing_required_facts(text, (path,)), [path], text)
            # The copy-check exemption must not strip it either.
            self.assertIn("mass_report.json", without_required_facts(text, (path,)), text)
        for text in ("Set nthreads=40 for the run.", "Set nthreads=4.5 for the run."):
            self.assertEqual(missing_required_facts(text, ("nthreads=4",)), ["nthreads=4"], text)
        self.assertEqual(missing_required_facts("Use report.json here.", ("port.json",)), ["port.json"])
        # Unchanged: case, quotes, backticks, spaces, and sentence punctuation.
        for text in (
            "Write it to /root/mass_report.json.",
            "Write it to `/root/mass_report.json`, then stop.",
            "Write it to (/root/mass_report.json) at the end?",
            "Write it to\n  /ROOT/MASS_REPORT.JSON now.",
            "Use path:/root/mass_report.json as the output.",   # a word before the colon
            "Use --output=/root/mass_report.json here.",
            "Write it to **/root/mass_report.json** now.",
            "/root/mass_report.json is the output.",
        ):
            self.assertEqual(missing_required_facts(text, (path,)), [], text)
        self.assertEqual(missing_required_facts("Set nthreads=4, then run.", ("nthreads=4",)), [])
        self.assertEqual(missing_required_facts('Read the "Material  ID".', ("material id",)), [])

    def test_history_must_contain_required_facts_in_user_turns(self) -> None:
        history = [
            {"role": "user", "content": "How do I read the scan file?"},
            {"role": "assistant", "content": "Write the result to /root/answer.json at the end."},
        ]
        found = history_issues(history, source_request=TARGET, required_facts=("/root/answer.json",))
        self.assertTrue(any("required fact missing" in issue for issue in found))


if __name__ == "__main__":
    unittest.main()
