"""Tests for deterministic Unrelated donor selection."""

from __future__ import annotations

import unittest

from scripts.data.create_stage2_base import create_donor_map, lexical_terms


class Stage2BaseTest(unittest.TestCase):
    def test_terms_remove_common_instruction_words(self) -> None:
        self.assertEqual(lexical_terms("You must create a seismic catalog"), {"seismic", "catalog"})

    def test_donor_map_chooses_least_similar_task_deterministically(self) -> None:
        tasks = {
            "a": {"instruction_text": "seismic earthquake wave catalog"},
            "b": {"instruction_text": "earthquake seismic station phase"},
            "c": {"instruction_text": "invoice accounting fraud payment"},
        }
        first = create_donor_map(list(tasks), tasks, 282)
        second = create_donor_map(list(tasks), tasks, 282)
        self.assertEqual(first, second)
        pairs = {item["target_task_id"]: item["donor_task_id"] for item in first}
        self.assertEqual(pairs["a"], "c")
        self.assertEqual(pairs["b"], "c")


if __name__ == "__main__":
    unittest.main()
