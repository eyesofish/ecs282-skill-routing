"""Exercise 005's cohort, strict scoring handoff, and offline rewrite reuse."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.integration import run_dev105_bm25 as driver


class Dev105Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "output"
        self.source = driver.ROOT / driver.SOURCE
        self.cases = list(driver._records(self.source))
        self.ids = [r["case_id"] for r in self.cases]
        self.rank = [f"skill-{i}" for i in range(20)]
        self.history_free = driver.ROOT / driver.CASES
        self.identity = {"cases_sha256": "base", "candidate_count": 20,
                         "candidate_sha256": "poolhash", "retrieval_commit": "rev",
                         "tokenizer_sha256": {"tokenizer.json": "tokenhash"}}
        self.flags = ["--retrieval-repo", str(self.base), "--model-dir", str(self.base),
                      "--candidates", str(self.base / "pool"), "--output-dir", str(self.out)]
        self.paid = []
        self.scored = []
        self.swap_offline_ranks = False
        self.malformed_top20 = False
        self.failed_offline_score = False

    def emit_run(self, dest, run_id, strategy):
        dest.mkdir(parents=True, exist_ok=True)
        config = {
            "schema_version": 1, "run_id": run_id, "strategy": strategy, "method": "bm25",
            "top_k": 20, "simulated": False, "input_sha256": driver.SOURCE_SHA256,
            "input_file": str(self.source), "status": "completed", "total": 105, "succeeded": 105, "failed": 0,
            "bm25": {"python": driver.sys.executable, "retrieval_repo": str(self.base),
                     "model_dir": str(self.base), "candidates": str(self.base / "pool"),
                     "retrieval_revision": "rev", "retrieval_code_dirty": False,
                     "candidates_sha256": "poolhash", "tokenizer_files_sha256": {"tokenizer.json": "tokenhash"}},
        }
        if strategy == "query_rewriting":
            config["rewrite"] = {**driver.REWRITE_SETTINGS, "requested_model": "deepseek-flash"}
        driver.write_json(dest / "run_config.json", config)
        predictions = [{"case_id": k, "status": "success", "schema_version": "1.0", "run_id": run_id,
                        "method": "bm25", "strategy": strategy, "ranked_skill_ids": self.rank} for k in self.ids]
        if strategy == "fixed_window" and self.malformed_top20:
            predictions[0]["ranked_skill_ids"] = self.rank[:-1]
        audits = []
        for i, k in enumerate(self.ids):
            row = {"case_id": k, "status": "success", "pool_size": 20, "effective_query": "query",
                   "query_tokens_before": 6, "query_tokens_after": 6, "truncated": False}
            if strategy == "query_rewriting":
                row["rewrite"] = {**config["rewrite"], "query": f"saved query {i}",
                                  "returned_model": "deepseek-flash", "requested_at": "2026-11-21T19:40:00Z",
                                  "http_status": 200, "latency_ms": 10,
                                  "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}}
            audits.append(row)
        driver.write_rows(dest / "predictions.jsonl", predictions)
        driver.write_rows(dest / "query-audit.jsonl", audits)

    def execute(self, command, root, *, api_key=None):
        if command[0] == "go":
            self.assertIsNone(api_key)
            return
        if "--strategy" in command:
            strategy = command[command.index("--strategy") + 1]
            if strategy == "query_rewriting":
                self.assertEqual(api_key, "test-only")
                self.paid.append(strategy)
            else:
                self.assertIsNone(api_key)
            self.assertEqual(Path(command[command.index("--input") + 1]), self.source)
            self.assertNotIn("--gold", command)
            self.emit_run(Path(command[command.index("--output-dir") + 1]),
                          command[command.index("--run-id") + 1], strategy)
            return
        self.assertIsNone(api_key)
        self.assertEqual(Path(command[1]).name, "reference_bm25.py")
        rows = list(driver._records(Path(command[command.index("--cases") + 1])))
        self.assertEqual(rows, [{"case_id": k, "current_request": f"saved query {i}"} for i, k in enumerate(self.ids)])
        rankings = [{"case_id": k, "ranked_skill_ids": self.rank} for k in self.ids]
        if self.swap_offline_ranks:
            rankings[3]["ranked_skill_ids"] = list(reversed(self.rank))
        driver.write_rows(Path(command[command.index("--output") + 1]), rankings)

    def score(self, root, out, run_id, candidates, *, cases, strategy, expected_count):
        self.assertEqual((out.name, candidates, cases, expected_count),
                         (strategy, self.base / "pool", self.source, 105))
        self.scored.append(strategy)
        if self.failed_offline_score and strategy == "query_only":
            return {"status": "failed", "reason": "invalid evaluation"}
        return {"status": "passed"}

    def invoke(self, flags=(), key="test-only"):
        with (patch.dict(os.environ, {"DEEPSEEK_API_KEY": key}),
              patch.object(driver, "environment_versions", return_value={}),
              patch.object(driver, "preflight", return_value=([], set(self.rank), self.identity)),
              patch.object(driver, "_execute", side_effect=self.execute),
              patch.object(driver, "score_predictions", side_effect=self.score),
              patch.object(driver, "compare", return_value={"status": "passed"})):
            code = driver.main(self.flags + list(flags))
        return code, json.loads((self.out / "result.json").read_text(encoding="utf-8"))

    def test_fresh_drives_three_strategies_and_replays_all_saved_queries(self):
        code, summary = self.invoke()
        self.assertEqual((code, summary["overall"]), (0, "passed"))
        self.assertEqual(self.paid, ["query_rewriting"])
        self.assertEqual(self.scored, list(driver.STRATEGIES))
        self.assertEqual(summary["stages"]["query_rewriting/replay"]["compared_positions"], 2100)
        self.assertEqual(summary["inputs"]["cases_sha256"], driver.SOURCE_SHA256)
        self.assertNotIn("test-only", json.dumps(summary))

    def test_portable_rewrite_cache_needs_no_credential(self):
        prior = self.base / "old" / "runner"
        self.emit_run(prior, "previous-rewrite", "query_rewriting")
        path = prior / "run_config.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        config["input_file"] = "/other/machine/identical-cases.jsonl"
        config["bm25"]["python"] = "/other/machine/python"
        driver.write_json(path, config)
        code, summary = self.invoke(["--rewrite-run", str(prior)], key="")
        self.assertEqual((code, summary["overall"], self.paid), (0, "passed", []))
        self.assertEqual((self.out / "query_rewriting/runner/run_config.json").read_bytes(), path.read_bytes())
        self.assertEqual(summary["stages"]["query_rewriting/runner"]["api_calls_this_command"], 0)

    def test_cache_cannot_change_cohort_tokenizer_or_model(self):
        prior = self.base / "old" / "runner"
        self.emit_run(prior, "previous", "query_rewriting")
        path = prior / "run_config.json"
        original = path.read_text(encoding="utf-8")
        for parent, field, value in [(None, "input_sha256", "wrong"),
                                     ("bm25", "tokenizer_files_sha256", {}),
                                     ("rewrite", "requested_model", "other-model")]:
            with self.subTest(field=field):
                self.out = self.base / field
                self.flags[-1] = str(self.out)
                config = json.loads(original)
                (config if parent is None else config[parent])[field] = value
                driver.write_json(path, config)
                code, summary = self.invoke(["--rewrite-run", str(prior)], key="")
                self.assertEqual((code, self.paid), (1, []))
                self.assertEqual(summary["stages"]["query_rewriting/validation"]["status"], "failed")
                self.assertEqual(summary["stages"]["comparison"]["status"], "not_run")

    def test_bad_usage_and_offline_rank_changes_are_visible(self):
        with self.assertRaisesRegex(ValueError, "token counts"):
            driver.check_rewrite({**driver.REWRITE_SETTINGS, "query": "text", "returned_model": "model",
                                  "requested_at": "2026-11-21T19:40:00Z", "http_status": 200,
                                  "usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 8}},
                                 driver.REWRITE_SETTINGS, "case")
        self.swap_offline_ranks = True
        code, summary = self.invoke()
        self.assertEqual(code, 1)
        self.assertEqual(summary["stages"]["query_rewriting/replay"]["status"], "failed")
        report = json.loads((self.out / "query_rewriting/replay-parity.json").read_text(encoding="utf-8"))
        self.assertEqual(report["mismatch_count"], 20)

    def test_offline_failures_skip_new_api_calls_but_preserve_independent_checks(self):
        for field in ("malformed_top20", "failed_offline_score"):
            with self.subTest(failure=field):
                self.out = self.base / field
                self.flags[-1] = str(self.out)
                setattr(self, field, True)
                self.scored.clear()
                code, summary = self.invoke()
                self.assertEqual((code, self.paid, self.scored), (1, [], ["query_only", "fixed_window"]))
                self.assertEqual(summary["stages"]["query_rewriting/runner"]["status"], "not_run")
                self.assertIn("skipped", summary["stages"]["query_rewriting/runner"]["reason"])
                setattr(self, field, False)

        self.out = self.base / "cached-offline"
        self.flags[-1] = str(self.out)
        self.malformed_top20 = True
        prior = self.base / "old" / "runner"
        self.emit_run(prior, "previous", "query_rewriting")
        code, summary = self.invoke(["--rewrite-run", str(prior)], key="")
        self.assertEqual((code, self.paid), (1, []))
        self.assertEqual(summary["stages"]["query_rewriting/replay"]["status"], "passed")

    def test_matrix_rejects_changed_bytes_and_missing_cells(self):
        path = self.base / "changed.jsonl"
        driver.write_rows(path, self.cases[:-1])
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            driver.load_matrix(path, self.history_free)
        with (patch.object(driver, "SOURCE_SHA256", driver.hashlib.sha256(path.read_bytes()).hexdigest()),
              self.assertRaisesRegex(ValueError, "missing")):
            driver.load_matrix(path, self.history_free)

    def test_missing_key_avoids_paid_run_and_reserves_outputs(self):
        code, result = self.invoke(key="")
        self.assertEqual((code, self.paid, self.scored), (1, [], []))
        self.assertEqual(result["stages"]["preflight"]["status"], "failed")
        self.assertEqual(driver.main(self.flags), 1)
