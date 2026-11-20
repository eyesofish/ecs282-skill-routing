"""Tests for the canonical fixed-history token counting policy."""

from __future__ import annotations

import unittest

from scripts.data.history_tokenization import (
    HistoryValidationError,
    accepted_token_range,
    count_history_tokens,
    validate_history_structure,
)


class WhitespaceTokenizer:
    """Small deterministic tokenizer used without model dependencies."""

    def encode(self, text: str, *, add_special_tokens: bool) -> list[int]:
        if add_special_tokens:
            raise AssertionError("history counting must disable special tokens")
        return list(range(len(text.split())))


class HistoryTokenizationTest(unittest.TestCase):
    def test_proposal_targets_use_five_percent_ranges(self) -> None:
        self.assertEqual(accepted_token_range(500, 0.05), (475, 525))
        self.assertEqual(accepted_token_range(2000, 0.05), (1900, 2100))
        self.assertEqual(accepted_token_range(4000, 0.05), (3800, 4200))

    def test_counts_only_message_content(self) -> None:
        history = [
            {"role": "user", "content": "one two"},
            {"role": "assistant", "content": "three four five"},
        ]
        self.assertEqual(count_history_tokens(history, WhitespaceTokenizer()), 5)

    def test_rejects_nonalternating_roles(self) -> None:
        history = [
            {"role": "user", "content": "question"},
            {"role": "user", "content": "another question"},
        ]
        with self.assertRaisesRegex(HistoryValidationError, "expected 'assistant'"):
            validate_history_structure(history)

    def test_rejects_history_ending_with_user(self) -> None:
        with self.assertRaisesRegex(HistoryValidationError, "end with an assistant"):
            validate_history_structure([{"role": "user", "content": "question"}])

    def test_rejects_extra_message_fields(self) -> None:
        history = [
            {"role": "user", "content": "question", "hidden": "value"},
            {"role": "assistant", "content": "answer"},
        ]
        with self.assertRaisesRegex(HistoryValidationError, "exactly role and content"):
            validate_history_structure(history)


if __name__ == "__main__":
    unittest.main()
