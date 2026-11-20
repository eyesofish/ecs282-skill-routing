"""Tests for the history-dependent diagnostic request verifier."""

from __future__ import annotations

import copy
import hashlib
import json
import unittest
from pathlib import Path

from scripts.data.verify_history_dependent_requests import (
    DependentRequestError,
    contains_term,
    gold_name_terms,
    read_jsonl,
    select_tasks,
    validate_records,
)


ROOT = Path(__file__).resolve().parents[1]
ORIGINAL = (
    "Recover missing values in an Excel file `budget.xlsx`. Missing values are marked "
    "with \"???\". Analyze the relationships between sheets and save as `out.xlsx` please."
)
RECORD = {
    "schema_version": "1.0",
    "dependent_id": "t__dependent__v1",
    "task_id": "t",
    "split": "test",
    "dependent_request": "Fill in the gaps in the file I shared earlier.",
    "removed_details": ["Excel file `budget.xlsx`", "Analyze the relationships between sheets"],
    "blocked_terms": ["Excel", "xlsx", "sheets"],
    "review": {"status": "pending", "reviewer": None, "notes": ""},
}


def validate(record: dict, **overrides) -> dict:
    options = {
        "originals": {"t": ORIGINAL},
        "expected_task_ids": ["t"],
        "test_ids": {"t"},
        "gold_terms": {"t": {"gt/data-recovery-tool", "data-recovery-tool", "data recovery tool"}},
    }
    options.update(overrides)
    return validate_records([record], **options)


class HistoryDependentRequestTest(unittest.TestCase):
    def test_valid_record_passes(self) -> None:
        summary = validate(copy.deepcopy(RECORD))
        self.assertEqual(summary["records"], 1)
        self.assertEqual(summary["review_status"], {"pending": 1})

    def test_removed_detail_must_be_copied_exactly(self) -> None:
        record = copy.deepcopy(RECORD)
        record["removed_details"].append("an Excel workbook")
        with self.assertRaisesRegex(DependentRequestError, "not copied exactly"):
            validate(record)

    def test_removed_detail_must_not_remain(self) -> None:
        record = copy.deepcopy(RECORD)
        record["dependent_request"] = "Do the same for the file I shared earlier: Analyze the relationships between sheets."
        record["blocked_terms"] = ["Excel"]
        with self.assertRaisesRegex(DependentRequestError, "still present"):
            validate(record)

    def test_blocked_terms_match_whole_words_only(self) -> None:
        self.assertTrue(contains_term("Write the XLSX file", "xlsx"))
        self.assertFalse(contains_term("Make it pass the test", "ass"))
        self.assertTrue(contains_term("use matched filtering here", "matched filtering"))
        record = copy.deepcopy(RECORD)
        record["dependent_request"] = "Fill in the gaps in the spreadsheet file I shared earlier, the xlsx one."
        with self.assertRaisesRegex(DependentRequestError, "blocked term"):
            validate(record)

    def test_requires_reference_to_earlier_turns(self) -> None:
        record = copy.deepcopy(RECORD)
        record["dependent_request"] = "Fill in the gaps in this file."
        with self.assertRaisesRegex(DependentRequestError, "no reference"):
            validate(record)

    def test_rejects_gold_skill_names(self) -> None:
        record = copy.deepcopy(RECORD)
        record["dependent_request"] = "Use the data recovery tool on the file I shared earlier."
        with self.assertRaisesRegex(DependentRequestError, "gold skill"):
            validate(record)

    def test_selection_must_match_policy(self) -> None:
        with self.assertRaisesRegex(DependentRequestError, "differs from policy"):
            validate(copy.deepcopy(RECORD), expected_task_ids=["other"])

    def test_select_tasks_filters_by_length_and_orders_by_hash(self) -> None:
        base = [
            {"task_id": "a", "current_request": "short request"},
            {"task_id": "b", "current_request": "short request"},
            {"task_id": "c", "current_request": "word " * 50},
            {"task_id": "d", "current_request": "short request"},
        ]
        policy = {"max_request_words": 10, "order_key": "k:", "count": 2}
        expected = sorted(["a", "b", "d"], key=lambda t: hashlib.sha256(f"k:{t}".encode()).hexdigest())[:2]
        self.assertEqual(select_tasks(base, {"a", "b", "c", "d"}, policy), expected)

    def test_gold_name_terms_include_slugs(self) -> None:
        terms = gold_name_terms([{"task_id": "t", "core_gt_ids": ["gt/pid-controller"], "relevance": {}}])
        self.assertIn("pid controller", terms["t"])

    def test_tracked_artifact_is_valid(self) -> None:
        policy = json.loads((ROOT / "data/config/history_dependent_selection.json").read_text("utf-8"))
        split = json.loads((ROOT / "data/splits/dev_test_split.json").read_text("utf-8"))
        test_ids = set(split["test_task_ids"])
        base = read_jsonl(ROOT / "data/stage2/test_no_history_cases.jsonl")
        records = read_jsonl(ROOT / "data/stage2/history_dependent_requests.jsonl")
        summary = validate_records(
            records,
            originals={case["task_id"]: case["current_request"] for case in base},
            expected_task_ids=select_tasks(base, test_ids, policy),
            test_ids=test_ids,
            gold_terms=gold_name_terms(read_jsonl(ROOT / "data/stage2/test_gold.jsonl")),
        )
        self.assertEqual(summary["records"], 20)


if __name__ == "__main__":
    unittest.main()
