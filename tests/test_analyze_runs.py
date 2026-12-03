from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.analysis.analyze_runs import (
    ALL_HISTORY,
    AnalysisInputError,
    analyze,
    bootstrap_ci,
    load_report,
    main,
    paired_difference,
)


CONDITIONS = ("no-history", "related-500", "unrelated-500")
TASKS = ("task-a", "task-b", "task-c")


def metrics(value: float) -> dict[str, float]:
    return {"Hit@1": value, "Hit@5": value, "MRR@20": value, "NDCG@10": value}


def make_cases(conditions=CONDITIONS) -> dict[str, dict]:
    return {
        f"{task}__{condition}__v1": {"task_id": task, "condition_id": condition}
        for task in TASKS
        for condition in conditions
    }


def make_run(strategy: str, method: str, score, conditions=CONDITIONS) -> dict:
    """score(task, condition) -> metric value for every metric."""
    cases = make_cases(conditions)
    return {
        "run_id": f"{strategy}-{method}",
        "strategy": strategy,
        "method": method,
        "complete": True,
        "path": "memory",
        "cases": {
            case_id: {"status": "success", "metrics": metrics(score(c["task_id"], c["condition_id"]))}
            for case_id, c in cases.items()
        },
    }


LABELS = {"task-a": "single", "task-b": "multi", "task-c": "multi"}


class StatisticsTest(unittest.TestCase):
    def test_bootstrap_is_deterministic_and_brackets_constant(self) -> None:
        self.assertEqual(bootstrap_ci([0.5, 0.5, 0.5], 500, 1), (0.5, 0.5))
        values = [0.0, 1.0, 0.5, 0.25]
        self.assertEqual(bootstrap_ci(values, 500, 7), bootstrap_ci(values, 500, 7))
        low, high = bootstrap_ci(values, 2000, 7)
        self.assertLessEqual(low, sum(values) / 4)
        self.assertGreaterEqual(high, sum(values) / 4)
        self.assertIsNone(bootstrap_ci([1.0], 500, 7))

    def test_paired_difference_counts_wins_ties_losses(self) -> None:
        left = {"a": metrics(1.0), "b": metrics(0.5), "c": metrics(0.0)}
        right = {"a": metrics(0.0), "b": metrics(0.5), "c": metrics(1.0)}
        result = paired_difference(left, right, 100, 1)["metrics"]["MRR@20"]
        self.assertEqual((result["wins"], result["ties"], result["losses"]), (1, 1, 1))
        self.assertAlmostEqual(result["mean_difference"], 0.0)

    def test_paired_difference_rejects_unmatched_tasks(self) -> None:
        with self.assertRaises(AnalysisInputError):
            paired_difference({"a": metrics(1)}, {"b": metrics(1)}, 10, 1)


class AnalysisTest(unittest.TestCase):
    def setUp(self) -> None:
        # History lowers query_only by 0.25 (Unrelated by 0.5); rewriting is
        # unaffected by history.
        penalty = {"no-history": 0.0, "related-500": 0.25, "unrelated-500": 0.5}
        self.runs = [
            make_run("query_only", "bm25", lambda t, c: 1.0 - penalty[c]),
            make_run("query_rewriting", "bm25", lambda t, c: 1.0),
        ]
        self.analysis = analyze(self.runs, make_cases(), LABELS, samples=200, seed=1)

    def find(self, key: str, **fields) -> dict:
        matches = [
            entry for entry in self.analysis[key]
            if all(entry.get(name) == value for name, value in fields.items())
        ]
        self.assertEqual(len(matches), 1, fields)
        return matches[0]

    def test_versus_no_history(self) -> None:
        entry = self.find("versus_no_history", strategy="query_only",
                          condition_id="unrelated-500", label_type="all")
        self.assertAlmostEqual(entry["metrics"]["MRR@20"]["mean_difference"], -0.5)
        self.assertEqual(entry["metrics"]["MRR@20"]["losses"], 3)
        pooled = self.find("versus_no_history", strategy="query_only",
                           condition_id=ALL_HISTORY, label_type="all")
        self.assertAlmostEqual(pooled["metrics"]["MRR@20"]["mean_difference"], -0.375)
        self.assertEqual(pooled["tasks"], 3)

    def test_related_versus_unrelated(self) -> None:
        entry = self.find("related_versus_unrelated", strategy="query_only",
                          length=500, label_type="all")
        self.assertAlmostEqual(entry["metrics"]["Hit@1"]["mean_difference"], 0.25)

    def test_strategy_comparison_is_paired_by_case(self) -> None:
        entry = self.find("strategy_comparisons", left="query_rewriting",
                          right="query_only", condition_id="related-500",
                          label_type="all")
        self.assertAlmostEqual(entry["metrics"]["NDCG@10"]["mean_difference"], 0.25)
        self.assertEqual(entry["metrics"]["NDCG@10"]["ci95"], [0.25, 0.25])

    def test_label_type_split(self) -> None:
        single = self.find("versus_no_history", strategy="query_only",
                           condition_id="related-500", label_type="single")
        multi = self.find("versus_no_history", strategy="query_only",
                          condition_id="related-500", label_type="multi")
        self.assertEqual((single["tasks"], multi["tasks"]), (1, 2))
        self.assertEqual(self.analysis["inputs"]["single_label_tasks"], 1)

    def test_summary_counts_failures(self) -> None:
        self.runs[0]["cases"]["task-a__related-500__v1"]["status"] = "error"
        analysis = analyze(self.runs, make_cases(), LABELS, samples=10, seed=1)
        row = next(r for r in analysis["summary"]
                   if r["strategy"] == "query_only" and r["label_type"] == "all"
                   and r["condition_id"] == "related-500")
        self.assertEqual(row["failed"], 1)

    def test_duplicate_configuration_rejected(self) -> None:
        with self.assertRaises(AnalysisInputError):
            analyze([self.runs[0], self.runs[0]], make_cases(), LABELS, samples=10, seed=1)


DEPENDENT_CONDITIONS = (
    "dependent-no-history",
    "dependent-related-500",
    "dependent-related-2000",
    "dependent-related-4000",
)


class DependentCaseFileTest(unittest.TestCase):
    """Issue #18: the dependent case file's baseline is dependent-no-history."""

    def setUp(self) -> None:
        # Without history the dependent request lacks the needed details.
        gain = {"dependent-no-history": 0.0, "dependent-related-500": 0.5,
                "dependent-related-2000": 0.25, "dependent-related-4000": 0.0}
        self.runs = [make_run("query_rewriting", "bm25", lambda t, c: 0.25 + gain[c],
                              DEPENDENT_CONDITIONS)]
        self.analysis = analyze(self.runs, make_cases(DEPENDENT_CONDITIONS), LABELS,
                                samples=100, seed=1)

    def test_history_conditions_are_paired_with_dependent_no_history(self) -> None:
        rows = [e for e in self.analysis["versus_no_history"] if e["label_type"] == "all"]
        found = {e["condition_id"]: e for e in rows}
        self.assertEqual(
            set(found),
            {"dependent-related-500", "dependent-related-2000", "dependent-related-4000",
             ALL_HISTORY},
        )
        self.assertEqual({e["baseline_condition_id"] for e in rows}, {"dependent-no-history"})
        self.assertAlmostEqual(
            found["dependent-related-500"]["metrics"]["MRR@20"]["mean_difference"], 0.5
        )
        # all-history averages the three histories and excludes the baseline.
        self.assertAlmostEqual(found[ALL_HISTORY]["metrics"]["MRR@20"]["mean_difference"], 0.25)
        self.assertEqual(self.analysis["related_versus_unrelated"], [])

    def test_baseline_is_listed_first(self) -> None:
        order = [r["condition_id"] for r in self.analysis["summary"] if r["label_type"] == "all"]
        self.assertEqual(order[0], "dependent-no-history")

    def test_mixed_case_file_is_rejected(self) -> None:
        conditions = CONDITIONS + DEPENDENT_CONDITIONS
        run = make_run("query_only", "bm25", lambda t, c: 1.0, conditions)
        with self.assertRaises(AnalysisInputError):
            analyze([run], make_cases(conditions), LABELS, samples=10, seed=1)


class ReportLoadingTest(unittest.TestCase):
    def write_report(self, directory: Path, name: str, *, complete: bool = True,
                     policy: str = "error", drop: str | None = None,
                     strategy: str = "query_only") -> Path:
        per_case = [
            {"case_id": case_id, "task_id": case["task_id"], "status": "success",
             "metrics": metrics(1.0 if case["condition_id"] == "no-history" else 0.5)}
            for case_id, case in make_cases().items() if case_id != drop
        ]
        report = {
            "schema_version": "1.0", "complete": complete,
            "incomplete_policy": policy,
            "run": {"run_id": name, "strategy": strategy, "method": "bm25"},
            "per_case": per_case,
        }
        path = directory / f"{name}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        return path

    def test_incomplete_report_needs_flag_and_zero_policy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_report(Path(tmp), "r", complete=False, policy="zero")
            with self.assertRaises(AnalysisInputError):
                load_report(path, make_cases(), allow_incomplete=False)
            self.assertFalse(load_report(path, make_cases(), allow_incomplete=True)["complete"])
            strict = self.write_report(Path(tmp), "s", complete=False, policy="error")
            with self.assertRaises(AnalysisInputError):
                load_report(strict, make_cases(), allow_incomplete=True)

    def test_report_must_cover_case_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_report(Path(tmp), "r", drop="task-a__no-history__v1")
            with self.assertRaises(AnalysisInputError):
                load_report(path, make_cases(), allow_incomplete=False)

    def test_command_line_writes_all_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = root / "cases.jsonl"
            cases.write_text("".join(
                json.dumps({"case_id": cid, **case}) + "\n" for cid, case in make_cases().items()
            ), encoding="utf-8")
            gold = root / "gold.jsonl"
            gold.write_text("".join(
                json.dumps({"task_id": t, "core_gt_ids": ["x"] if LABELS[t] == "single" else ["x", "y"]}) + "\n"
                for t in TASKS
            ), encoding="utf-8")
            reports = [self.write_report(root, "qo"),
                       self.write_report(root, "qr", strategy="query_rewriting")]
            code = main(["--reports", *map(str, reports), "--cases", str(cases),
                         "--gold", str(gold), "--output-json", str(root / "a.json"),
                         "--output-md", str(root / "a.md"), "--output-csv", str(root / "a.csv"),
                         "--bootstrap-samples", "50"])
            self.assertEqual(code, 0)
            analysis = json.loads((root / "a.json").read_text(encoding="utf-8"))
            self.assertEqual(analysis["inputs"]["tasks"], 3)
            self.assertIn("History Condition minus No History", (root / "a.md").read_text(encoding="utf-8"))
            self.assertEqual(len((root / "a.csv").read_text(encoding="utf-8").splitlines()), 1 + 2 * 9)


if __name__ == "__main__":
    unittest.main()
