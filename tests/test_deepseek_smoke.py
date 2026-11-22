"""Exercise the two-history smoke command without an API account or model."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts.integration import dev15_stages, run_deepseek_smoke as smoke, run_dev15_bm25 as baseline


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class DeepSeekSmokeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="smoke test ")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "first"
        self.flags = ["--retrieval-repo", str(self.base), "--model-dir", str(self.base),
                      "--candidates", str(self.base / "candidate pool.jsonl"), "--output-dir", str(self.out)]
        self.ranking = [f"skill-{i}" for i in range(20)]
        self.missing = self.swap = self.wrong_model = False
        self.score_calls = []

    def run_cases(self, args, cases, run_id, identity, key):
        self.assertEqual(key, "unit-test")
        self.assertEqual(identity["cases_sha256"], hashlib.sha256(cases.read_bytes()).hexdigest())
        self.assertEqual(identity["dev15_cases_sha256"], "source")
        predictions, audits = [], []
        dest = args.output_dir / "runner"
        dest.mkdir()
        for i, case in enumerate(read_rows(cases)):
            prediction = {"case_id": case["case_id"], "ranked_skill_ids": self.ranking,
                          "method": "bm25", "schema_version": "1.0", "run_id": run_id,
                          "strategy": "query_rewriting", "status": "success"}
            audit = {"case_id": case["case_id"], "status": "success", "rewrite": {
                "query": f"saved rewrite {i}", "thinking": "disabled", "max_tokens": 128,
                "provider": "deepseek", "prompt_version": "standalone-en-v1", "returned_model": "observed-model",
                "requested_model": "wrong-model" if self.wrong_model else args.rewrite_model,
                "requested_at": "2026-11-21T00:00:00Z", "latency_ms": 300, "usage": {
                    "prompt_tokens": 75, "completion_tokens": 22, "total_tokens": 97}}}
            if i == 1 and self.missing:
                audit = {"case_id": case["case_id"], "status": "error"}
                prediction.update(status="error", error="failure", ranked_skill_ids=[])
            predictions.append(prediction)
            audits.append(audit)
        smoke.write_rows(dest / "predictions.jsonl", predictions)
        smoke.write_rows(dest / "query-audit.jsonl", audits)
        return {"status": "failed", "reason": "incomplete"} if self.missing else {"status": "passed"}

    def direct_reference(self, args, cwd):
        self.assertEqual(Path(args[1]).name, "reference_bm25.py")
        self.assertNotIn("--gold", args)
        cases = read_rows(Path(args[args.index("--cases") + 1]))
        records = []
        for i, row in enumerate(cases):
            self.assertEqual(row, {"case_id": smoke.CASE_IDS[i], "current_request": f"saved rewrite {i}"})
            ranking = self.ranking.copy()
            if self.swap and i == 1:
                ranking[-2:] = reversed(ranking[-2:])
            records.append({"case_id": row["case_id"], "ranked_skill_ids": ranking})
        smoke.write_rows(self.out / "reference.jsonl", records)

    def score(self, root, out, run_id, candidates, *, cases, strategy, expected_count):
        self.assertEqual((cases, strategy, expected_count), (out / "cases.jsonl", "query_rewriting", 2))
        self.score_calls.append(run_id)
        return {"status": "failed", "reason": "incomplete"} if self.missing else {"status": "passed"}

    def invoke(self):
        inputs = ([], set(self.ranking), {"cases_sha256": "source"})
        with (patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unit-test"}),
              patch.object(smoke, "preflight", return_value=inputs),
              patch.object(smoke, "run_cases", side_effect=self.run_cases),
              patch.object(smoke, "_execute", side_effect=self.direct_reference),
              patch.object(smoke, "score_predictions", side_effect=self.score)):
            code = smoke.main(self.flags)
        result = json.loads((self.out / "result.json").read_text(encoding="utf-8"))
        self.assertNotIn("unit-test", json.dumps(result))
        return code, result

    def test_selected_cases_and_rewrite_parity(self):
        code, result = self.invoke()
        self.assertEqual((code, result["overall"]), (0, "passed"))
        self.assertEqual(len(self.score_calls), 1)
        rows = read_rows(self.out / "cases.jsonl")
        self.assertEqual([row["case_id"] for row in rows], list(smoke.CASE_IDS))
        self.assertEqual([len(r["history"]) for r in rows], [10, 14])
        self.assertEqual(rows[0]["current_request"], rows[1]["current_request"])
        for r in rows:
            self.assertEqual(set(r), {"schema_version", "case_id", "split", "task_id",
                                      "condition_id", "current_request", "history"})
            self.assertTrue(all(set(m) == {"role", "content"} for m in r["history"]))
        report = json.loads((self.out / "parity.json").read_text())
        self.assertEqual((report["compared_positions"], report["mismatch_count"]), (40, 0))

    def test_two_position_difference_fails_even_if_scoring_passes(self):
        self.swap = True
        code, result = self.invoke()
        self.assertNotEqual(code, 0)
        self.assertEqual(result["stages"]["scoring"]["status"], "passed")
        self.assertEqual(result["stages"]["parity"]["status"], "failed")
        report = json.loads((self.out / "parity.json").read_text())
        self.assertEqual(report["mismatch_count"], 2)
        self.assertEqual(report["differences"][0]["case_id"], smoke.CASE_IDS[1])

    def test_partial_failure_keeps_remaining_reference_and_strict_score(self):
        self.missing = True
        code, result = self.invoke()
        self.assertNotEqual(code, 0)
        self.assertEqual(len(self.score_calls), 1)
        for stage in ("runner", "reference", "parity", "scoring"):
            self.assertEqual(result["stages"][stage]["status"], "failed")
        self.assertEqual(len(read_rows(self.out / "reference.jsonl")), 1)
        self.assertEqual(json.loads((self.out / "parity.json").read_text())["compared_positions"], 20)

    def test_wrong_model_metadata_blocks_reference_and_still_scores(self):
        self.wrong_model = True
        code, result = self.invoke()
        self.assertNotEqual(code, 0)
        self.assertEqual(result["stages"]["reference"]["status"], "failed")
        self.assertEqual(result["stages"]["parity"]["status"], "not_run")
        self.assertEqual(result["stages"]["scoring"]["status"], "passed")

    def test_no_key_fails_before_asset_load_or_runner(self):
        with (patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}), patch.object(smoke, "preflight") as inputs,
              patch.object(smoke, "run_cases") as runner):
            self.assertNotEqual(smoke.main(self.flags), 0)
        inputs.assert_not_called()
        runner.assert_not_called()
        result = json.loads((self.out / "result.json").read_text())
        self.assertEqual(result["stages"]["runner"]["status"], "not_run")

    def test_only_runner_receives_key(self):
        with (patch.dict(os.environ, {"DEEPSEEK_API_KEY": "unit-test"}),
              patch.object(dev15_stages.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as execute):
            dev15_stages._execute(["go", "build"], self.base)
            self.assertNotIn("DEEPSEEK_API_KEY", execute.call_args.kwargs["env"])
            dev15_stages._execute(["runner"], self.base, api_key="unit-test")
            self.assertEqual(execute.call_args.kwargs["env"]["DEEPSEEK_API_KEY"], "unit-test")
            execute.return_value = subprocess.CompletedProcess([], 1, "", "failure involving unit-test")
            with self.assertRaisesRegex(ValueError, r"failure involving \[redacted\]") as failure:
                dev15_stages._execute(["runner"], self.base, api_key="unit-test")
            self.assertNotIn("unit-test", str(failure.exception))

    def test_query_only_version_and_reference_children_drop_api_key(self):
        self.out.mkdir()
        (self.out / "reference.jsonl").touch()
        with (patch.dict(os.environ, {"DEEPSEEK_API_KEY": "fixture-key", "KEEP_ME": "keep"}),
              patch.object(baseline.subprocess, "check_output", return_value="go version test") as version,
              patch.object(baseline.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as reference):
            self.assertEqual(baseline.environment_versions()["go"], "go version test")
            self.assertEqual(baseline.run_reference(self.base, self.out, self.base, self.base, self.base)["status"],
                             "passed")
            for child in (version, reference):
                self.assertNotIn("DEEPSEEK_API_KEY", child.call_args.kwargs["env"])
                self.assertEqual(child.call_args.kwargs["env"]["KEEP_ME"], "keep")
