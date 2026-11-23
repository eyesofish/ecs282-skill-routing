import json
from pathlib import Path
import tempfile
import unittest

from scripts.integration.cohort_cases import load_cohort
from scripts.integration.run_deepseek_smoke import write_rows


DATA = Path(__file__).resolve().parents[1] / "data/stage2"
MAIN_CONDITIONS = ("no-history", "related-500", "related-2000", "related-4000",
                   "unrelated-500", "unrelated-2000", "unrelated-4000")
DIAGNOSTIC_CONDITIONS = ("dependent-no-history", "dependent-related-500",
                         "dependent-related-2000", "dependent-related-4000")


def case(task, request, condition, split):
    history = [] if condition.endswith("no-history") else [
        {"role": "user", "content": "I have the file."},
        {"role": "assistant", "content": "Which file?"},
    ]
    return {"schema_version": "1.0", "case_id": f"{task}__{condition}__v1",
            "task_id": task, "split": split, "condition_id": condition,
            "current_request": request, "history": history}


def formal_rows(cohort):
    if cohort == "main":
        filename, conditions, request_field = "test_no_history_cases.jsonl", MAIN_CONDITIONS, "current_request"
    else:
        filename = "history_dependent_requests.jsonl"
        conditions, request_field = DIAGNOSTIC_CONDITIONS, "dependent_request"
    with (DATA / filename).open(encoding="utf-8") as stream:
        return [case(row["task_id"], row[request_field], condition, "test")
                for row in map(json.loads, stream) for condition in conditions]


class CohortCasesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "cases.jsonl"

    def load(self, rows, cohort):
        self.path.unlink(missing_ok=True)
        write_rows(self.path, rows)
        return load_cohort(self.path, cohort)

    def test_full_grids_follow_generator_ids_and_preserve_file_order(self):
        for cohort, size in (("main", 420), ("diagnostic", 80)):
            with self.subTest(cohort=cohort):
                rows = formal_rows(cohort)[::-1]
                self.assertEqual(len(rows), size)
                self.assertEqual(self.load(rows, cohort), [row["case_id"] for row in rows])

    def test_formal_grid_rejects_wrong_identity_partial_data_and_duplicate_rows(self):
        for cohort in ("main", "diagnostic"):
            rows = formal_rows(cohort)
            wrong_request = [dict(row, current_request="A different request") for row in rows]
            wrong_task = [dict(row, task_id="other", case_id=f"other__{row['condition_id']}__v1")
                          if row["task_id"] == rows[0]["task_id"] else row for row in rows]
            for fault, bad_rows in (("wrong request", wrong_request), ("wrong task", wrong_task),
                                    ("missing", rows[:-1]), ("duplicate", [*rows[:-1], rows[0]])):
                with self.subTest(cohort=cohort, fault=fault), self.assertRaises(ValueError):
                    self.load(bad_rows, cohort)

    def test_dev_subset_allows_synthetic_cases_but_rejects_mixed_splits_and_bad_history(self):
        original = case("new-task", "Find the file", "no-history", "dev")
        related = case("new-task", "Find the file", "related-500", "dev")
        self.assertEqual(self.load([related, original], "dev"), [related["case_id"], original["case_id"]])
        for fault, bad in (("split", dict(related, split="test")), ("missing history", dict(related, history=[])),
                           ("nonempty no-history", dict(original, history=related["history"])),
                           ("changed request", dict(related, current_request="Different task")),
                           ("wrong case ID", dict(related, case_id="different-id"))):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.load([bad, original], "dev")
