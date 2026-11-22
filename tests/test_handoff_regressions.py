"""Regression tests for the Stage 1 data/scoring handoff problems in issue #2.

The first group runs the real command-line tools on copies of the tracked
Stage 1 files, exactly as the issue reproduces them. It needs the locally built
dataset (data/raw/eval_core and data/processed/candidates.jsonl) and is skipped
without it. To keep it fast, the tests use a reduced candidate file holding
every pool ID that the five tasks' labels or the smoke predictions mention.
The second group covers the evaluator entry-point problems in memory.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.evaluation.evaluate_predictions import EvaluationInputError, evaluate_run
from src.evaluation.metrics import compute_metrics


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "data/stage1/dev_cases.jsonl"
GOLD = ROOT / "data/stage1/dev_gold.jsonl"
SMOKE = ROOT / "examples/stage1_smoke_predictions.jsonl"
TASKS = ROOT / "data/raw/eval_core/tasks.jsonl"
RELEVANCE = ROOT / "data/raw/eval_core/relevance.json"
CANDIDATES = ROOT / "data/processed/candidates.jsonl"
HAVE_DATA = TASKS.exists() and RELEVANCE.exists() and CANDIDATES.exists()


def read_lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def write_lines(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@unittest.skipUnless(HAVE_DATA, "locally built SkillRouter data is not available")
class Stage1HandoffRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        selection = json.loads(
            (ROOT / "data/config/stage1_dev_selection.json").read_text("utf-8")
        )["task_ids"]
        relevance = json.loads(RELEVANCE.read_text("utf-8"))
        wanted: set[str] = set()
        for task_id in selection:
            wanted |= set(relevance[task_id]["core_gt_ids"])
            wanted |= set(relevance[task_id]["relevance"])
        for line in read_lines(SMOKE):
            wanted |= set(json.loads(line)["ranked_skill_ids"])
        kept = []
        with CANDIDATES.open(encoding="utf-8") as stream:
            for line in stream:
                if json.loads(line)["skill_id"] in wanted:
                    kept.append(line.rstrip("\n"))
        cls.candidates = write_lines(cls.root / "candidates.jsonl", kept)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def verify(self, cases: Path, gold: Path = GOLD) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "scripts/data/verify_stage1_cases.py",
             "--cases", str(cases), "--gold", str(gold),
             "--candidates", str(self.candidates)],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )

    def score(self, cases: Path, gold: Path = GOLD) -> tuple[int, dict | None, str]:
        output = self.root / "report.json"
        output.unlink(missing_ok=True)
        completed = subprocess.run(
            [sys.executable, "-m", "src.evaluation.evaluate_predictions",
             "--cases", str(cases), "--gold", str(gold),
             "--predictions", str(SMOKE), "--candidates", str(self.candidates),
             "--output", str(output)],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        report = json.loads(output.read_text("utf-8")) if output.exists() else None
        return completed.returncode, report, completed.stderr

    def swapped_case_ids(self) -> Path:
        lines = [json.loads(line) for line in read_lines(CASES)]
        lines[0]["case_id"], lines[1]["case_id"] = lines[1]["case_id"], lines[0]["case_id"]
        return write_lines(
            self.root / "swapped_cases.jsonl",
            [json.dumps(line, ensure_ascii=False, separators=(",", ":")) for line in lines],
        )

    # -- inputs that must keep passing

    def test_original_inputs_pass_and_score_one(self) -> None:
        self.assertEqual(self.verify(CASES).returncode, 0)
        code, report, _ = self.score(CASES)
        self.assertEqual(code, 0)
        self.assertTrue(report["complete"])
        self.assertEqual(set(report["aggregate"].values()), {1.0})

    def test_reordered_lines_still_pass_and_score_one(self) -> None:
        cases = write_lines(self.root / "reordered_cases.jsonl", read_lines(CASES)[::-1])
        gold = write_lines(self.root / "reordered_gold.jsonl", read_lines(GOLD)[::-1])
        self.assertEqual(self.verify(cases, gold).returncode, 0)
        code, report, _ = self.score(cases, gold)
        self.assertEqual(code, 0)
        self.assertEqual(set(report["aggregate"].values()), {1.0})

    # -- the three reproduced mismatches

    def test_swapped_case_ids_fail_verification_and_scoring(self) -> None:
        cases = self.swapped_case_ids()
        verified = self.verify(cases)
        self.assertNotEqual(verified.returncode, 0)
        self.assertIn("citation-check__no-history__v1", verified.stderr)
        self.assertIn("3d-scan-calc", verified.stderr)
        code, report, stderr = self.score(cases)
        self.assertNotEqual(code, 0)
        self.assertIsNone(report)
        self.assertIn("does not match", stderr)

    def test_gold_copied_from_another_task_fails_verification(self) -> None:
        records = [json.loads(line) for line in read_lines(GOLD)]
        records[0]["core_gt_ids"] = records[1]["core_gt_ids"]
        records[0]["relevance"] = records[1]["relevance"]
        gold = write_lines(
            self.root / "wrong_gold.jsonl",
            [json.dumps(record, separators=(",", ":")) for record in records],
        )
        verified = self.verify(CASES, gold)
        self.assertNotEqual(verified.returncode, 0)
        self.assertIn(records[0]["task_id"], verified.stderr)

    def test_dropped_task_fails_verification(self) -> None:
        cases = write_lines(self.root / "four_cases.jsonl", read_lines(CASES)[1:])
        gold = write_lines(self.root / "four_gold.jsonl", read_lines(GOLD)[1:])
        verified = self.verify(cases, gold)
        self.assertNotEqual(verified.returncode, 0)
        self.assertIn("3d-scan-calc", verified.stderr)


def full_case(task_id: str, **extra) -> dict:
    return {
        "schema_version": "1.0",
        "case_id": f"{task_id}__no-history__v1",
        "task_id": task_id,
        "split": "dev",
        "condition_id": "no-history",
        "current_request": f"Request for {task_id}",
        "history": [],
        **extra,
    }


def gold_record(task_id: str, core: list, relevance: dict) -> dict:
    return {"schema_version": "1.0", "task_id": task_id,
            "core_gt_ids": core, "relevance": relevance}


FILLERS = [f"filler-{index:02d}" for index in range(20)]


def prediction(case_id: str, ranked: list[str], **extra) -> dict:
    """A successful prediction, padded to the required 20 IDs."""
    padded = ranked + [skill for skill in FILLERS if skill not in ranked][: 20 - len(ranked)]
    return {
        "schema_version": "1.0", "run_id": "run", "case_id": case_id,
        "strategy": "query_only", "method": "bm25", "status": "success",
        "ranked_skill_ids": padded, **extra,
    }


class EvaluatorEntryRegressionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.cases = {
            case["case_id"]: case for case in (full_case("task-a"), full_case("task-b"))
        }
        self.gold = {
            "task-a": gold_record("task-a", ["skill-a"], {"skill-a": 3}),
            "task-b": gold_record("task-b", ["skill-b"], {"skill-b": 3}),
        }
        self.pool = {"skill-a", "skill-b", "other", *FILLERS}

    def perfect(self) -> list[dict]:
        return [prediction("task-a__no-history__v1", ["skill-a"]),
                prediction("task-b__no-history__v1", ["skill-b"])]

    def test_success_prediction_with_non_string_error_is_invalid(self) -> None:
        predictions = self.perfect()
        predictions[0]["error"] = 1
        report = evaluate_run(self.cases, self.gold, predictions, self.pool)
        self.assertFalse(report["complete"])
        self.assertEqual(report["counts"]["invalid"], 1)

    def test_case_with_answer_field_is_rejected(self) -> None:
        self.cases["task-a__no-history__v1"]["core_gt_ids"] = ["skill-a"]
        with self.assertRaises(EvaluationInputError):
            evaluate_run(self.cases, self.gold, self.perfect(), self.pool)

    def test_case_id_must_match_task_and_condition(self) -> None:
        self.cases["task-a__no-history__v1"]["task_id"] = "task-b"
        self.cases["task-b__no-history__v1"]["task_id"] = "task-a"
        with self.assertRaisesRegex(EvaluationInputError, "does not match"):
            evaluate_run(self.cases, self.gold, self.perfect(), self.pool)

    def test_empty_relevance_is_rejected_by_schema_and_evaluator(self) -> None:
        from jsonschema import Draft202012Validator

        schema = json.loads((ROOT / "contracts/v1/gold-label.schema.json").read_text("utf-8"))
        record = gold_record("task-a", ["skill-a"], {})
        self.assertFalse(Draft202012Validator(schema).is_valid(record))
        self.gold["task-a"] = record
        with self.assertRaises(EvaluationInputError):
            evaluate_run(self.cases, self.gold, self.perfect(), self.pool)

    def test_non_string_run_id_is_invalid_not_a_crash(self) -> None:
        predictions = self.perfect()
        predictions[0]["run_id"] = []
        report = evaluate_run(self.cases, self.gold, predictions, self.pool,
                              incomplete_policy="zero")
        self.assertEqual(report["counts"]["invalid"], 1)

    def test_non_string_gold_id_is_input_error_not_a_crash(self) -> None:
        self.gold["task-a"]["core_gt_ids"] = [{}]
        with self.assertRaises(EvaluationInputError):
            evaluate_run(self.cases, self.gold, self.perfect(), self.pool)

    def test_mixed_run_configurations_are_never_aggregated(self) -> None:
        predictions = self.perfect()
        predictions[1]["run_id"] = "another-run"
        for policy in ("error", "zero"):
            report = evaluate_run(self.cases, self.gold, predictions, self.pool,
                                  incomplete_policy=policy)
            self.assertFalse(report["complete"])
            self.assertIsNone(report["aggregate"])
            self.assertIsNone(report["run"])

    def test_huge_finite_relevance_gives_finite_ndcg(self) -> None:
        relevance = {"skill-a": 1.7e308, "skill-b": 1.7e308}
        metrics = compute_metrics(["skill-a", "skill-b"], {"skill-a"}, relevance)
        self.assertTrue(all(math.isfinite(value) for value in metrics.values()))
        self.assertAlmostEqual(metrics["NDCG@10"], 1.0)
        self.gold["task-a"] = gold_record("task-a", ["skill-a"], relevance)
        report = evaluate_run(self.cases, self.gold, self.perfect(), self.pool)
        json.dumps(report, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
