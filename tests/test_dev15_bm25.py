"""Run-level tests for the fixed dev15 baseline, with synthetic retrieval backends."""
import json
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from scripts.integration import run_dev15_bm25 as cli
from src.evaluation.evaluate_predictions import evaluate_run
from tests.dev15_input_cases import AssetTests, CohortTests, WorkspaceTests
from tests.dev15_parity_cases import PositionComparisonTests, RankingRecordTests
from tests.dev15_stage_cases import RunnerStageTests, StrictScoreTests


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def json_lines(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class BaselineFixture(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="baseline test ")
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        task_ids = [f"task-{i}" for i in range(15)]
        self.ids = [f"{task_id}__no-history__v1" for task_id in task_ids]
        self.skills = [f"Skill-{i}" for i in range(20)]
        self.cases = {
            key: {"case_id": key, "task_id": task_id, "condition_id": "no-history",
                  "split": "dev", "history": [], "current_request": key, "schema_version": "1.0"}
            for key, task_id in zip(self.ids, task_ids)
        }
        self.gold = {key: {"schema_version": "1.0", "task_id": key,
                           "core_gt_ids": [self.skills[0]], "relevance": {self.skills[0]: 3}}
                     for key in task_ids}
        self.steps = []
        self.swap = self.partial = self.missing_reference = self.no_predictions = False
        self.no_reference = self.bad_assets = False
        self.out = self.base / "first"
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name in ("preflight", "run_runner", "run_reference", "score_predictions"):
            self.stack.enter_context(patch.object(cli, name, side_effect=getattr(self, name)))
        self.stack.enter_context(redirect_stdout(StringIO()))
        self.stack.enter_context(redirect_stderr(StringIO()))

    def call(self, output=None):
        return cli.main(["--retrieval-repo", str(self.base / "b repo"),
                         "--candidates", str(self.base / "pool.jsonl"), "--model-dir", str(self.base),
                         "--output-dir", str(output or self.out)])

    def preflight(self, root, retrieval_repo, model_dir, candidates):
        self.steps.append("preflight")
        if self.bad_assets:
            raise ValueError("candidate hash differs")
        return self.ids, set(self.skills), {"candidate_count": len(self.skills)}

    def run_runner(self, root, out, run_id, retrieval_repo, model_dir, candidates, identity):
        self.steps.append("runner")
        if self.no_predictions:
            return {"status": "failed", "reason": "build failed"}
        (out / "runner").mkdir()
        rows = [{"schema_version": "1.0", "case_id": key, "run_id": run_id, "method": "bm25",
                 "strategy": "query_only", "status": "success", "ranked_skill_ids": self.skills.copy()}
                for key in self.ids]
        if self.swap:
            rows[-1]["ranked_skill_ids"][-2:] = reversed(self.skills[-2:])
        if self.partial:
            rows[-1].update(status="error", ranked_skill_ids=[], error="test error")
        json_lines(out / "runner/predictions.jsonl", rows)
        return {"status": "failed", "reason": "partial"} if self.partial else {"status": "passed"}

    def run_reference(self, root, out, retrieval_repo, model_dir, candidates):
        self.steps.append("reference")
        if self.no_reference:
            return {"status": "failed", "reason": "init failed"}
        keys = self.ids[:-1] if self.missing_reference else self.ids
        json_lines(out / "reference.jsonl", ({"case_id": key, "ranked_skill_ids": self.skills}
                                            for key in reversed(keys)))
        if self.missing_reference:
            return {"status": "failed", "reason": self.ids[-1]}
        return {"status": "passed"}

    def score_predictions(self, root, out, run_id, candidates):
        self.steps.append("scoring")
        pred = out / "runner/predictions.jsonl"
        rows = [json.loads(line) for line in pred.read_text(encoding="utf-8").splitlines()]
        report = evaluate_run(self.cases, self.gold, rows, set(self.skills), incomplete_policy="error")
        (out / "evaluation.json").write_text(json.dumps(report), encoding="utf-8")
        return ({"status": "passed"} if report["complete"] else
                {"status": "failed", "reason": "incomplete A report"})


class OrchestrationTests(BaselineFixture):
    def test_successful_stages_and_order(self):
        self.assertEqual(self.call(), 0)
        report = read_json(self.out / "result.json")
        self.assertEqual(report["overall"], "passed")
        self.assertEqual(list(report["stages"]), ["preflight", "runner", "reference", "parity", "scoring"])
        self.assertTrue(all(s["status"] == "passed" for s in report["stages"].values()))
        self.assertEqual(self.steps, ["preflight", "runner", "reference", "scoring"])
        self.assertEqual(read_json(self.out / "parity.json")["compared_positions"], 300)

    def test_preflight_error_blocks_consumers(self):
        self.bad_assets = True
        self.assertNotEqual(self.call(), 0)
        self.assertEqual(self.steps, ["preflight"])
        stages = read_json(self.out / "result.json")["stages"]
        self.assertIn("candidate hash", stages["preflight"]["reason"])
        for name in ("runner", "reference", "parity", "scoring"):
            self.assertEqual(stages[name]["status"], "not_run")
            self.assertTrue(stages[name]["reason"])

    def test_partial_c_output_is_scored(self):
        self.partial = True
        self.assertNotEqual(self.call(), 0)
        stages = read_json(self.out / "result.json")["stages"]
        self.assertEqual(stages["scoring"]["status"], "failed")
        self.assertEqual(read_json(self.out / "evaluation.json")["counts"]["error"], 1)
        self.assertEqual(read_json(self.out / "parity.json")["compared_cases"], 14)

    def test_partial_reference_still_compares_and_scores(self):
        self.missing_reference = True
        self.assertNotEqual(self.call(), 0)
        self.assertEqual(read_json(self.out / "parity.json")["compared_positions"], 280)
        self.assertTrue(read_json(self.out / "evaluation.json")["complete"])
        self.assertEqual(read_json(self.out / "result.json")["overall"], "failed")

    def test_missing_predictions_and_reference_have_distinct_effects(self):
        for missing, stage, expected_score in (("no_predictions", "runner", "not_run"),
                                               ("no_reference", "reference", "passed")):
            with self.subTest(missing=missing):
                self.no_predictions = self.no_reference = False
                setattr(self, missing, True)
                out = self.base / missing
                self.assertNotEqual(self.call(out), 0)
                stages = read_json(out / "result.json")["stages"]
                self.assertEqual(stages[stage]["status"], "failed")
                self.assertEqual(stages["parity"]["status"], "not_run")
                self.assertEqual(stages["scoring"]["status"], expected_score)

    def test_last_two_swapped_leaves_a_metrics_identical_but_fails_run(self):
        self.assertEqual(self.call(), 0)
        self.swap = True
        other = self.base / "swapped"
        self.assertNotEqual(self.call(other), 0)
        self.assertEqual(read_json(self.out / "evaluation.json")["aggregate"],
                         read_json(other / "evaluation.json")["aggregate"])
        self.assertEqual(read_json(other / "parity.json")["mismatch_count"], 2)
        stages = read_json(other / "result.json")["stages"]
        self.assertEqual(stages["scoring"]["status"], "passed")
        self.assertEqual(stages["parity"]["status"], "failed")


class PublicationTests(BaselineFixture):
    def test_each_failed_or_skipped_stage_fails_overall(self):
        for name in cli.STAGES:
            for status in ("failed", "not_run"):
                with self.subTest(name=name, status=status):
                    stages = {stage: {"status": "passed"} for stage in cli.STAGES}
                    stages[name] = {"status": status, "reason": "injected"}
                    self.assertEqual(cli.overall_status(stages), "failed")

    def test_write_or_rename_failure_cannot_publish_success(self):
        for fail_at in ("encoding", "replace"):
            out = self.base / fail_at
            replace = os.replace
            def rename(source, target):
                if Path(target).name == "result.json":
                    raise OSError("full disk")
                return replace(source, target)
            encoder = json.dump
            def dump(value, stream, **kw):
                if "overall" in value:
                    stream.write("{")
                    raise OSError("short write")
                return encoder(value, stream, **kw)
            failure = (patch.object(cli.os, "replace", side_effect=rename) if fail_at == "replace"
                       else patch.object(cli.json, "dump", side_effect=dump))
            with self.subTest(fail_at=fail_at), failure:
                self.assertNotEqual(self.call(out), 0)
                self.assertFalse((out / "result.json").exists())
                self.assertTrue((out / "parity.json").is_file())
                self.assertTrue((out / "evaluation.json").is_file())
                self.assertFalse(list(out.glob("*.tmp")))


class ReproductionTests(BaselineFixture):
    def test_two_fresh_runs_and_existing_path_rejected(self):
        self.assertEqual(self.call(), 0)
        original = {p.relative_to(self.out): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}
        other = self.base / "second"
        self.assertEqual(self.call(other), 0)
        first, second = [read_json(p / "result.json") for p in (self.out, other)]
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertNotIn(str(self.out), json.dumps(second))
        def ranks(out):
            rows = (out / "runner/predictions.jsonl").read_text(encoding="utf-8").splitlines()
            return {r["case_id"]: r["ranked_skill_ids"] for r in map(json.loads, rows)}
        self.assertEqual(ranks(self.out), ranks(other))
        self.assertEqual(read_json(self.out / "evaluation.json")["aggregate"],
                         read_json(other / "evaluation.json")["aggregate"])
        self.assertNotEqual(self.call(), 0)
        self.assertEqual(original, {p.relative_to(self.out): p.read_bytes()
                                    for p in self.out.rglob("*") if p.is_file()})
