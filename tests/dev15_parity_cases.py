import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from scripts.integration.dev15_parity import compare_files


class ParityFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.predictions = root / "predictions.jsonl"
        self.reference = root / "reference.jsonl"
        self.case_ids = [f"case-{i}" for i in range(15)]
        self.skills = ["Skill-A", "skill-a", "≤"] + [f"s{i}" for i in range(17)]
        self.pool = {*self.skills, "spare"}
        self.reference_rows = [
            {"case_id": case_id, "ranked_skill_ids": list(self.skills)} for case_id in self.case_ids
        ]
        self.prediction_rows = [
            dict(row, schema_version="1.0", run_id="trial", strategy="query_only",
                 method="bm25", status="success") for row in deepcopy(self.reference_rows)
        ]

    def write_inputs(self):
        for path, rows in ((self.reference, self.reference_rows),
                           (self.predictions, self.prediction_rows)):
            with path.open("w", encoding="utf-8") as out:
                for row in rows:
                    print(json.dumps(row, ensure_ascii=False), file=out)

    def compare(self):
        return compare_files(self.case_ids, self.pool, self.predictions, self.reference, "trial")


class RankingRecordTests(ParityFixture):
    def test_invalid_list_on_either_side_excludes_its_case(self):
        variants = {
            "19": self.skills[:-1],
            "21": self.skills + ["spare"],
            "duplicate": self.skills[:-1] + self.skills[:1],
            "outside": self.skills[:-1] + ["OUTSIDE"],
            "empty": self.skills[:-1] + [""],
            "number": self.skills[:-1] + [3],
            "object": {"first": "Skill-A"},
        }
        for side in (self.reference_rows, self.prediction_rows):
            for label, ranking in variants.items():
                with self.subTest(side=side is self.reference_rows, label=label):
                    side[3]["ranked_skill_ids"] = ranking
                    self.write_inputs()
                    result = self.compare()
                    self.assertEqual((result["status"], result["compared_cases"]), ("failed", 14))
                    self.assertIn("case-3", [diff.get("case_id") for diff in result["differences"]])
            side[3]["ranked_skill_ids"] = list(self.skills)

    def test_duplicate_extra_or_malformed_row_never_passes(self):
        for path, rows in ((self.reference, self.reference_rows),
                           (self.predictions, self.prediction_rows)):
            for extra, expected_count in (
                (json.dumps(rows[0]), 14),
                (json.dumps(dict(rows[0], case_id="extra")), 15),
                ("{broken", 15),
            ):
                with self.subTest(side=path.name, extra=extra):
                    self.write_inputs()
                    with path.open("a", encoding="utf-8") as out:
                        print(extra, file=out)
                    result = self.compare()
                    self.assertEqual(result["status"], "failed")
                    self.assertEqual(result["compared_cases"], expected_count)
                    self.assertEqual(result["mismatch_count"], 0)
                    self.assertTrue(result["differences"])

    def test_successful_predictions_must_be_from_this_run_and_match_contract(self):
        original = self.prediction_rows[4]
        for change in ({"run_id": "earlier"}, {"strategy": "fixed_window"}, {"method": "e5"},
                       {"schema_version": 1}, {"status": "error", "ranked_skill_ids": [],
                                                "error": "timeout"}, {"extra": True}):
            with self.subTest(change=change):
                self.prediction_rows[4] = dict(original, **change)
                self.write_inputs()
                result = self.compare()
                self.assertEqual((result["status"], result["compared_cases"]), ("failed", 14))
                self.assertIn("case-4", [diff.get("case_id") for diff in result["differences"]])


class PositionComparisonTests(ParityFixture):
    def test_reversed_reference_rows_preserve_all_positions_and_case_sensitive_ids(self):
        self.reference_rows.reverse()
        self.write_inputs()
        result = self.compare()
        self.assertEqual(result["status"], "passed")
        self.assertEqual(result["expected_cases"], 15)
        self.assertEqual((result["compared_cases"], result["compared_positions"]), (15, 300))
        self.assertEqual((result["mismatch_count"], result["differences"]), (0, []))

    def test_swapped_last_two_ranks_name_first_position_and_both_values(self):
        ranks = self.reference_rows[5]["ranked_skill_ids"]
        ranks[-2:] = reversed(ranks[-2:])
        self.write_inputs()
        result = self.compare()
        self.assertEqual(result["status"], "failed")
        self.assertEqual((result["compared_cases"], result["compared_positions"]), (15, 300))
        self.assertEqual(result["mismatch_count"], 2)
        difference, = result["differences"]
        self.assertEqual(difference["case_id"], "case-5")
        self.assertEqual(difference["rank"], 19)
        self.assertEqual(difference["runner_id"], self.skills[18])
        self.assertEqual(difference["reference_id"], self.skills[19])

    def test_missing_reference_keeps_14_pairs_and_names_missing_case(self):
        del self.reference_rows[9]
        self.write_inputs()
        result = self.compare()
        self.assertEqual(result["status"], "failed")
        self.assertEqual((result["compared_cases"], result["compared_positions"]), (14, 280))
        self.assertEqual(result["mismatch_count"], 0)
        difference, = result["differences"]
        self.assertEqual(difference["case_id"], "case-9")
        self.assertEqual(difference["side"], "reference")
        self.assertEqual(difference["kind"], "missing")
