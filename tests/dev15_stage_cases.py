"""Contract tests for the C runner and A's strict evaluation stage."""

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.integration import dev15_stages as stages
from src.evaluation.evaluate_predictions import evaluate_run
from src.evaluation.metrics import METRIC_NAMES


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class RunnerStageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="dev15 test ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / "run one"
        self.output.mkdir()
        self.repo = self.root / "retrieval checkout"
        self.model = self.root / "local tokenizer"
        self.candidates = self.root / "hard pool.jsonl"
        self.cases = self.root / "data/stage2/dev_no_history_cases.jsonl"
        self.cases.parent.mkdir(parents=True)
        self.ids = [f"case-{i}" for i in range(15)]
        write_rows(self.cases, [{"case_id": case_id} for case_id in self.ids])
        self.identity = {
            "cases_sha256": "cases-hash", "candidate_sha256": "pool-hash",
            "retrieval_commit": "b-revision", "tokenizer_sha256": {"tokenizer.json": "hash"},
            "candidate_count": 79141,
        }
        self.config = {
            "schema_version": 1, "run_id": "run-1", "strategy": "query_only",
            "method": "bm25", "top_k": 20, "simulated": False, "input_file": str(self.cases),
            "input_sha256": "cases-hash", "status": "completed",
            "total": 15, "succeeded": 15, "failed": 0,
            "bm25": {
                "candidates_sha256": "pool-hash", "retrieval_revision": "b-revision",
                "retrieval_code_dirty": False, "tokenizer_files_sha256": {"tokenizer.json": "hash"},
                "retrieval_repo": str(self.repo), "python": sys.executable,
                "candidates": str(self.candidates), "model_dir": str(self.model),
                "retrieval_timeout": "5m0s",
            },
        }
        self.predictions = [
            {"case_id": case_id, "schema_version": "1.0", "run_id": "run-1", "method": "bm25",
             "strategy": "query_only", "status": "success", "ranked_skill_ids": [str(i) for i in range(20)]}
            for case_id in self.ids
        ]
        self.audit = [{"case_id": case_id, "status": "success", "pool_size": 79141}
                      for case_id in self.ids]

    def stage(self, *, build_code=0, exit_code=0, omit_summary=False):
        calls = []

        def execute(args, **options):
            argv = list(map(str, args))
            calls.append(argv)
            self.assertEqual(options["cwd"], self.root)
            if argv[0] == "go":
                return subprocess.CompletedProcess(argv, build_code, "", "build diagnostic")
            runner_dir = self.output / "runner"
            runner_dir.mkdir(exist_ok=True)
            write_rows(runner_dir / "predictions.jsonl", self.predictions)
            write_rows(runner_dir / "query-audit.jsonl", self.audit)
            if not omit_summary:
                (runner_dir / "run_config.json").write_text(json.dumps(self.config), encoding="utf-8")
            return subprocess.CompletedProcess(argv, exit_code, "", "runner diagnostic")

        with patch.object(stages.subprocess, "run", side_effect=execute):
            result = stages.run_runner(self.root, self.output, "run-1", self.repo, self.model,
                                       self.candidates, self.identity)
        return calls, result

    def test_build_and_invoke_with_exact_paths_and_args(self):
        calls, result = self.stage()
        self.assertEqual(result["status"], "passed", result)
        build, cli = calls
        self.assertEqual(build[:3], ["go", "build", "-o"])
        self.assertEqual(build[-1], "./cmd/runner")
        self.assertEqual(cli[0], build[3])
        self.assertFalse(Path(cli[0]).exists())
        self.assertEqual(dict(zip(cli[1::2], cli[2::2])), {
            "--input": str(self.cases), "--output-dir": str(self.output / "runner"),
            "--run-id": "run-1", "--retriever": "bm25", "--strategy": "query_only",
            "--top-k": "20", "--retrieval-repo": str(self.repo), "--python": sys.executable,
            "--candidates": str(self.candidates), "--model-dir": str(self.model),
            "--retrieval-timeout": "5m",
        })

    def test_build_failure_skips_runner(self):
        calls, result = self.stage(build_code=1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["status"], "failed")
        self.assertIn("build", result["reason"])

    def test_partial_run_preserves_failed_prediction(self):
        self.config.update(status="completed_with_errors", succeeded=14, failed=1)
        self.predictions[1].update(status="error", ranked_skill_ids=[], error="retrieval failed")
        _, result = self.stage(exit_code=1)
        self.assertEqual(result["status"], "failed")
        self.assertIn("runner/predictions.jsonl", result["evidence"])
        rows = (self.output / "runner/predictions.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(json.loads(rows[1]), self.predictions[1])

    def test_missing_summary_is_failure(self):
        self.assertEqual(self.stage(omit_summary=True)[1]["status"], "failed")

    def test_mismatched_config_is_failure_even_with_zero_exit(self):
        valid = copy.deepcopy(self.config)
        for field, value in {"simulated": True, "run_id": "old-run", "top_k": 19, "method": "e5",
                             "input_sha256": "wrong", "strategy": "other", "total": 14}.items():
            with self.subTest(field=field):
                self.config = {**valid, field: value}
                self.assertEqual(self.stage()[1]["status"], "failed")
        for field, value in {"retrieval_code_dirty": True, "retrieval_revision": "other",
                             "candidates_sha256": "other", "tokenizer_files_sha256": {}}.items():
            with self.subTest(field=field):
                self.config = {**valid, "bm25": {**valid["bm25"], field: value}}
                self.assertEqual(self.stage()[1]["status"], "failed")

    def test_wrong_pool_or_duplicate_audit_case(self):
        self.audit[0]["pool_size"] = 79140
        self.assertEqual(self.stage()[1]["status"], "failed")
        self.audit[0] = self.audit[1]
        self.assertEqual(self.stage()[1]["status"], "failed")


class StrictScoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.output = self.root / "run"
        self.output.mkdir()
        self.candidates = self.root / "pool.jsonl"
        self.valid = {
            "schema_version": "1.0", "incomplete_policy": "error", "complete": True,
            "validation_errors": [], "run": {"run_id": "run-1", "strategy": "query_only", "method": "bm25"},
            "counts": {"expected": 15, "predictions_received": 15, "success": 15,
                       "error": 0, "missing": 0, "invalid": 0, "unexpected": 0},
            "aggregate": dict.fromkeys(METRIC_NAMES, 0.0),
        }

    def stage(self, report, code=0):
        def execute(args, **options):
            argv = list(map(str, args))
            self.assertEqual(options["cwd"], self.root)
            self.assertEqual(argv[:3], [sys.executable, "-m", "src.evaluation.evaluate_predictions"])
            self.assertEqual(dict(zip(argv[3::2], argv[4::2])), {
                "--cases": str(self.root / "data/stage2/dev_no_history_cases.jsonl"),
                "--gold": str(self.root / "data/stage2/dev_gold.jsonl"),
                "--predictions": str(self.output / "runner/predictions.jsonl"),
                "--candidates": str(self.candidates), "--incomplete-policy": "error",
                "--output": str(self.output / "evaluation.json"),
            })
            if report is not None:
                (self.output / "evaluation.json").write_text(json.dumps(report), encoding="utf-8")
            return subprocess.CompletedProcess(argv, code, "", "evaluation diagnostic")

        with patch.object(stages.subprocess, "run", side_effect=execute):
            return stages.score_predictions(self.root, self.output, "run-1", self.candidates)

    def test_complete_strict_report(self):
        self.assertEqual(self.stage(self.valid)["status"], "passed")

    def test_zero_exit_with_partial_or_wrong_report(self):
        for field, value in {"schema_version": 1, "complete": False, "incomplete_policy": "zero",
                             "validation_errors": ["duplicate prediction"]}.items():
            with self.subTest(field=field):
                self.assertEqual(self.stage({**self.valid, field: value})["status"], "failed")
        for field, value in {"run_id": "old", "method": "rrf", "strategy": "fixed_window"}.items():
            with self.subTest(field=field):
                report = {**self.valid, "run": {**self.valid["run"], field: value}}
                self.assertEqual(self.stage(report)["status"], "failed")
        for field, count in self.valid["counts"].items():
            with self.subTest(field=field):
                report = {**self.valid, "counts": {**self.valid["counts"], field: abs(count - 1)}}
                self.assertEqual(self.stage(report)["status"], "failed")

    def test_nonfinite_or_absent_metric(self):
        for metric in METRIC_NAMES:
            for value in (None, float("nan"), float("inf"), True):
                with self.subTest(metric=metric, value=value):
                    report = copy.deepcopy(self.valid)
                    if value is None:
                        del report["aggregate"][metric]
                    else:
                        report["aggregate"][metric] = value
                    self.assertEqual(self.stage(report)["status"], "failed")

    def test_failed_process_and_missing_report(self):
        self.assertEqual(self.stage(None, code=2)["status"], "failed")
        self.assertEqual(self.stage(None)["status"], "failed")
        self.assertEqual(self.stage(self.valid, code=1)["status"], "failed")

    def test_real_evaluator_rejects_invalid_predictions_and_counts_legal_errors(self):
        ids = [f"skill-{i}" for i in range(20)]
        cases, gold, predictions = {}, {}, []
        for i in range(15):
            task = f"task-{i}"
            case = task + "__no-history__v1"
            cases[case] = dict(schema_version="1.0", case_id=case, task_id=task, split="dev",
                               condition_id="no-history", current_request="test", history=[])
            gold[task] = dict(schema_version="1.0", task_id=task, core_gt_ids=ids[:1],
                              relevance={ids[0]: 3})
            predictions.append(dict(schema_version="1.0", case_id=case, **self.valid["run"],
                                    status="success", ranked_skill_ids=ids))
        for label, rows, counter in [
            ("duplicate case", predictions + predictions[:1], "invalid"),
            ("short", [{**predictions[0], "ranked_skill_ids": ids[:-1]}, *predictions[1:]], "invalid"),
            ("duplicate ID", [{**predictions[0], "ranked_skill_ids": [ids[1], *ids[1:]]}, *predictions[1:]], "invalid"),
            ("outside pool", [{**predictions[0], "ranked_skill_ids": ["unknown", *ids[1:]]}, *predictions[1:]], "invalid"),
            ("error row", [{**predictions[0], "status": "error", "error": "lookup failed",
                            "ranked_skill_ids": []}, *predictions[1:]], "error"),
        ]:
            with self.subTest(kind=label):
                report = evaluate_run(cases, gold, rows, set(ids), incomplete_policy="error")
                self.assertFalse(report["complete"])
                self.assertEqual(report["counts"][counter], 1)
                self.assertEqual(self.stage(report)["status"], "failed")
