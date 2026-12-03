import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.integration import run_cohort_matrix as matrix
from scripts.integration.run_deepseek_smoke import write_rows
from scripts.integration.run_dev105_bm25 import REWRITE_SETTINGS


class CohortMatrixTests(unittest.TestCase):
    """Exercise the CLI with on-disk runner artifacts and no Go, GPU or network calls."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cases = self.root / "cases.jsonl"
        self.case_id = "demo__no-history__v1"
        write_rows(self.cases, [{"schema_version": "1.0", "case_id": self.case_id, "task_id": "demo",
                                 "split": "dev", "condition_id": "no-history", "history": [],
                                 "current_request": "Find the file."}])
        self.out = self.root / "out"
        self.calls = []
        self.source = self.root / "saved"
        self.settings = {**REWRITE_SETTINGS, "requested_model": "deepseek-flash", "timeout": "1m0s"}
        self.pool = [f"skill-{n}" for n in range(20)]
        self.identity = {"candidate_count": len(self.pool), "candidate_sha256": "pool", "retrieval_commit": "B",
                         "tokenizer_sha256": {}, "cache_manifest_sha256": "cache",
                         "encoder": {"device": "cpu", "torch_num_threads": 2, "batch_size": 1}}
        self.break_cell = None
        self.corrupt_query = False
        self.interrupt_live = False

    def evidence(self, path, method, strategy, run_id, replay=None):
        path.mkdir(parents=True)
        backend = {"retrieval_revision": "B", "retrieval_code_dirty": False, "candidates_sha256": "pool",
                   "tokenizer_files_sha256": {}, "python": matrix.sys.executable, "retrieval_repo": str(self.root),
                   "model_dir": str(self.root), "candidates": str(self.root)}
        config = {"schema_version": 1, "top_k": 20, "run_id": run_id, "method": method, "strategy": strategy,
                  "simulated": False, "input_file": str(self.cases),
                  "input_sha256": hashlib.sha256(self.cases.read_bytes()).hexdigest(),
                  "status": "completed", "total": 1, "succeeded": 1, "failed": 0}
        if method == "bm25":
            config["bm25"] = backend
        else:
            config["retrieval"] = {**backend, "cache_dir": str(self.root), "cache_manifest_sha256": "cache",
                                   "device": "cpu", "num_threads": 2, "batch_size": 1}
        audit = {"case_id": self.case_id, "status": "success", "pool_size": len(self.pool),
                 "query_tokens_before": 4, "query_tokens_after": 4, "truncated": False, "effective_query": "find file"}
        if strategy == "query_rewriting":
            config["rewrite"] = self.settings
            audit["rewrite"] = {**self.settings, "http_status": 200, "query": "find file", "latency_ms": 10,
                                "returned_model": "deepseek-flash", "requested_at": "2026-11-19T12:30:00Z",
                                "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}}
            if replay:
                previous = json.loads((replay / "run_config.json").read_text(encoding="utf-8"))
                config["rewrite_replay"] = {"source_run_id": previous["run_id"], "api_calls": 0,
                    "source_config_sha256": hashlib.sha256((replay / "run_config.json").read_bytes()).hexdigest(),
                    "source_audit_sha256": hashlib.sha256((replay / "query-audit.jsonl").read_bytes()).hexdigest()}
                audit["rewrite"]["source_run_id"] = previous["run_id"]
                if self.corrupt_query:
                    audit["rewrite"]["query"] += " changed"
        (path / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        write_rows(path / "query-audit.jsonl", [audit])
        rank = self.pool[:3] if (method, strategy) == self.break_cell else self.pool
        write_rows(path / "predictions.jsonl",
                   [{"schema_version": "1.0", "run_id": run_id, "method": method, "strategy": strategy,
                     "case_id": self.case_id, "ranked_skill_ids": rank, "status": "success"}])

    def execute(self, cmd, cwd, *, api_key=None):
        if cmd[0] == "go":
            self.assertIsNone(api_key)
            return
        options = dict(zip(cmd[1::2], cmd[2::2]))
        method, strategy = options["--retriever"], options["--strategy"]
        self.assertNotIn("--gold", options)
        self.assertEqual(Path(options["--input"]), self.cases)
        self.assertEqual("--cache-dir" in options, method in ("e5", "rrf"))
        replay = Path(options["--rewrite-run"]) if "--rewrite-run" in options else None
        self.calls.append((method, strategy, replay, api_key))
        if self.interrupt_live and api_key:
            raise ValueError("connection interrupted before the runner published its evidence")
        self.evidence(Path(options["--output-dir"]), method, strategy, options["--run-id"], replay)

    def invoke(self, *rewrite_flags):
        flags = ["--cases", str(self.cases), "--cohort", "dev", "--output-dir", str(self.out)]
        for opt in ("retrieval-repo", "model-dir", "candidates", "cache-dir"):
            flags.extend(["--" + opt, str(self.root)])
        with (patch.object(matrix, "_execute", side_effect=self.execute),
              patch.object(matrix, "asset_inputs", return_value=(set(self.pool), self.identity)),
              patch.dict(os.environ, {"DEEPSEEK_API_KEY": "test-only"})):
            code = matrix.main([*flags, *rewrite_flags])
        return code, json.loads((self.out / "result.json").read_text(encoding="utf-8"))

    def test_live_records_once_and_replays_exact_first_batch(self):
        code, result = self.invoke("--live-rewrites")
        self.assertEqual((code, result["overall"], len(result["cells"])), (0, "passed", 9))
        self.assertEqual(len({(m, s) for m, s, _, _ in self.calls}), 9)
        self.assertTrue(all(strategy in ("query_only", "fixed_window") and replay is None and key is None
                            for _, strategy, replay, key in self.calls[:6]))
        self.assertEqual(result["api_calls_this_command"], 1)
        source = self.out / "bm25/query_rewriting/runner"
        self.assertEqual([(m, s, r, k) for m, s, r, k in self.calls if s == "query_rewriting"], [
            ("bm25", "query_rewriting", None, "test-only"), ("e5", "query_rewriting", source, None),
            ("rrf", "query_rewriting", source, None)])

    def test_offline_reuses_one_source_without_forwarding_a_credential(self):
        self.evidence(self.source, "bm25", "query_rewriting", "previous")
        code, result = self.invoke("--rewrite-run", str(self.source))
        self.assertEqual((code, result["overall"]), (0, "passed"))
        self.assertEqual([r for _, s, r, _ in self.calls if s == "query_rewriting"], [self.source] * 3)
        self.assertTrue(all(key is None for _, _, _, key in self.calls))
        self.assertEqual(result["api_calls_this_command"], 0)

    def test_invalid_rankings_stop_before_any_live_call(self):
        self.break_cell = ("e5", "fixed_window")
        code, result = self.invoke("--live-rewrites")
        self.assertEqual((code, result["overall"]), (1, "failed"))
        self.assertFalse(any(key for _, _, _, key in self.calls))

    def test_interrupted_live_cell_is_never_retried_or_reported_as_free(self):
        self.interrupt_live = True
        code, result = self.invoke("--live-rewrites")
        self.assertEqual((code, result["overall"], result["failed_stage"]), (1, "failed", "bm25/query_rewriting"))
        self.assertIsNone(result["api_calls_this_command"])
        self.assertEqual(sum(s == "query_rewriting" for _, s, _, _ in self.calls), 1)

    def test_replayed_audit_changing_a_query_fails_without_retry(self):
        self.corrupt_query = True
        code, result = self.invoke("--live-rewrites")
        self.assertEqual((code, result["overall"]), (1, "failed"))
        self.assertEqual(sum(key is not None for _, _, _, key in self.calls), 1)

    def test_saved_rewrites_from_different_cases_never_reach_a_live_request(self):
        self.evidence(self.source, "bm25", "query_rewriting", "other")
        path = self.source / "run_config.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**config, "input_sha256": "different"}), encoding="utf-8")
        code, result = self.invoke("--rewrite-run", str(self.source))
        self.assertEqual((code, result["overall"]), (1, "failed"))
        self.assertFalse(any(s == "query_rewriting" for _, s, _, _ in self.calls))
