"""Tests for the manual review sheet sampler."""

from __future__ import annotations

import unittest

from scripts.data.history_review_sheet import pick_samples, render


def case(task: str, condition: str, history: bool = True) -> dict:
    return {
        "case_id": f"{task}__{condition}__v1", "task_id": task, "condition_id": condition,
        "current_request": "Please do the thing we discussed.",
        "history": [{"role": "user", "content": "Hi?"}, {"role": "assistant", "content": "Yes."}]
        if history else [],
    }


class ReviewSheetTest(unittest.TestCase):
    def test_takes_one_fallback_and_one_clean_history_per_condition(self) -> None:
        cases = [case(t, c) for t in "abcdef" for c in ("related-500", "unrelated-500")]
        cases += [case(t, "no-history", history=False) for t in "abcdef"]
        metadata = {c["case_id"]: {"quality_fallback": c["task_id"] in "ab"} for c in cases}
        samples = pick_samples(cases, metadata, per_condition=2)
        self.assertEqual(len(samples), 4)
        self.assertNotIn("no-history", {s["condition_id"] for s in samples})
        for condition in ("related-500", "unrelated-500"):
            flags = [metadata[s["case_id"]]["quality_fallback"]
                     for s in samples if s["condition_id"] == condition]
            self.assertEqual(sorted(flags), [False, True])
        # Fixed order: the same input gives the same sample.
        self.assertEqual(samples, pick_samples(list(reversed(cases)), metadata, per_condition=2))

    def test_dependent_details_show_where_they_appear(self) -> None:
        sample = case("a", "dependent-related-500")
        metadata = {sample["case_id"]: {
            "quality_fallback": True, "quality_issues": ["message 0: minor"],
            "required_fact_message_index": {"`out.json`": 0, "detail two": 0},
            "inserted_required_facts": [{"message_index": 0, "facts": ["detail two"]}],
        }}
        dependent = {"a": {"removed_details": ["`out.json`", "detail two"]}}
        text = render([sample], metadata, dependent, ["cases.jsonl"])
        self.assertIn("- `` `out.json` `` → message 0\n", text)
        self.assertIn("- `detail two` → message 0 *", text)
        self.assertIn("message 0: minor", text)
        self.assertIn("| 1 | `a__dependent-related-500__v1` | dependent-related-500 | yes |", text)


if __name__ == "__main__":
    unittest.main()
