import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.integration import dev15_stages
from scripts.integration import run_dev105_matrix as matrix
from scripts.integration.run_deepseek_smoke import write_rows
from src.evaluation.evaluate_predictions import evaluate_run


class Dev105MatrixTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out"
        self.source = self.root / "cases.jsonl"
        self.case = {"case_id": "task__no-history__v1", "task_id": "task", "condition_id": "no-history",
                     "split": "dev", "history": [], "schema_version": "1.0", "current_request": "Find a mesh"}
        write_rows(self.source, [self.case])
        self.ids = [self.case["case_id"]]
        self.skills = [f"skill-{i}" for i in range(20)]
        self.identity = {"cases_sha256": matrix.SOURCE_SHA256, "candidate_sha256": "pool",
                         "candidate_count": 20, "retrieval_commit": "revision", "tokenizer_sha256": {"tok": "abc"},
                         "cache_manifest_sha256": "manifest", "encoder": {"device": "cpu", "batch_size": 32,
                         "torch_num_threads": 6}}
        self.calls = []
        self.bad_method = self.bad_replay = self.partial_reference = False

    def execute(self, cmd, root):
        if cmd[0] == "go":
            return
        if "--strategy" not in cmd:
            self.assertEqual(Path(cmd[1]).name, "dev105_reference.py")
            self.assertEqual(cmd[cmd.index("--rewrite-run") + 1], str(matrix.REWRITE_DIR))
            cells = {f"{m}/{s}": {} for m, s in self.calls}
            matrix.write_json(self.out / "reference-parity.json",
                {"status": "passed", "compared_cells": len(cells), "compared_cases": len(cells),
                 "compared_positions": 20 if self.partial_reference else 20 * len(cells),
                 "mismatch_count": 0, "cells": cells})
            return
        method, strategy = (cmd[cmd.index(flag) + 1] for flag in ("--retriever", "--strategy"))
        self.calls.append((method, strategy))
        self.assertEqual("--cache-dir" in cmd, method in ("e5", "rrf"))
        self.assertEqual("--rewrite-run" in cmd, strategy == "query_rewriting")
        self.assertNotIn("--rewrite-model", cmd)
        self.assertNotIn("--gold", cmd)
        run_id = cmd[cmd.index("--run-id") + 1]
        folder = Path(cmd[cmd.index("--output-dir") + 1])
        folder.mkdir()
        backend = {"python": matrix.sys.executable, "retrieval_repo": str(self.root), "model_dir": str(self.root),
                   "candidates": str(self.root), "retrieval_revision": "revision", "retrieval_code_dirty": False,
                   "candidates_sha256": "pool", "tokenizer_files_sha256": {"tok": "abc"}}
        config = {"schema_version": 1, "run_id": run_id, "strategy": strategy, "method": method, "top_k": 20,
                  "simulated": False, "input_sha256": matrix.SOURCE_SHA256, "input_file": str(self.source),
                  "total": 1, "succeeded": 1, "failed": 0, "status": "completed"}
        if method == "bm25":
            config["bm25"] = backend
        else:
            config["retrieval"] = {**backend, "cache_dir": str(self.root), "cache_manifest_sha256": "manifest",
                                   "device": "cpu", "num_threads": 6, "batch_size": 32}
        audit = {"case_id": self.ids[0], "status": "success", "pool_size": 20, "query_tokens_before": 8,
                 "query_tokens_after": 8, "truncated": False, "effective_query": self.case["current_request"]}
        if strategy == "fixed_window":
            audit["window"] = {"history_messages_total": 0, "history_messages_kept": 0, "partial_oldest": False,
                               "history_clipped": False, "current_tokens_before": 8,
                               "assembled_query": self.case["current_request"]}
        if strategy == "query_rewriting":
            config["rewrite_replay"] = {**matrix.REPLAY_ID, "api_calls": 1 if self.bad_replay else 0}
        write_rows(folder / "query-audit.jsonl", [audit])
        matrix.write_json(folder / "run_config.json", config)
        ids = self.skills[::-1] if method == "e5" else self.skills
        written_method = "bm25" if self.bad_method and method == "rrf" else method
        write_rows(folder / "predictions.jsonl",
                   [{"case_id": self.ids[0], "status": "success", "schema_version": "1.0", "run_id": run_id,
                     "method": written_method, "strategy": strategy, "ranked_skill_ids": ids}])

    def evaluate(self, cmd, root):
        self.assertEqual(cmd[cmd.index("--incomplete-policy") + 1], "error")
        predictions = list(matrix._records(Path(cmd[cmd.index("--predictions") + 1])))
        gold = {"task": {"schema_version": "1.0", "task_id": "task", "core_gt_ids": ["skill-0"],
                         "relevance": {"skill-0": 3}}}
        report = evaluate_run({self.ids[0]: self.case}, gold, predictions, set(self.skills), incomplete_policy="error")
        matrix.write_json(Path(cmd[cmd.index("--output") + 1]), report)

    def invoke(self):
        flags = ["--output-dir", str(self.out)]
        for option in ("retrieval-repo", "model-dir", "cache-dir", "candidates"):
            flags.extend(["--" + option, str(self.root)])
        with (patch.object(matrix, "inputs", return_value=(self.ids, set(self.skills), self.identity)),
              patch.object(matrix, "SOURCE", self.source), patch.object(matrix, "environment_versions", return_value={}),
              patch.object(matrix, "_execute", side_effect=self.execute),
              patch.object(dev15_stages, "_execute", side_effect=self.evaluate)):
            code = matrix.main(flags)
        return code, json.loads((self.out / "result.json").read_text(encoding="utf-8"))

    def test_matrix_runs_all_methods_and_pairs_scores_by_case(self):
        code, result = self.invoke()
        self.assertEqual((code, result["overall"], result["api_calls_this_command"]), (0, "passed", 0))
        self.assertEqual(len(set(self.calls)), 9)
        with (self.out / "paired.csv").open(encoding="utf-8", newline="") as stream:
            row, = csv.DictReader(stream)
        self.assertEqual((row["case_id"], row["e5_fixed_window_top1"]), (self.ids[0], self.skills[-1]))
        self.assertEqual(float(row["bm25_query_rewriting_Hit@1"]), 1)
        self.assertEqual(float(row["e5_query_rewriting_Hit@1"]), 0)
        self.assertEqual(len(list(self.out.glob("*/*/evaluation.json"))), 9)

    def test_mislabeled_rankings_or_live_rewrite_fail(self):
        self.bad_method = True
        self.bad_replay = True
        code, result = self.invoke()
        self.assertEqual((code, result["overall"]), (1, "failed"))
        for name in ("rrf/query_only/validation", "rrf/query_only/scoring", "e5/query_rewriting/validation"):
            self.assertEqual(result["stages"][name]["status"], "failed")
        self.assertEqual(result["stages"]["reference"]["status"], "not_run")
        self.assertFalse((self.out / "paired.csv").exists())

    def test_incomplete_reference_cannot_attest_all_positions(self):
        self.partial_reference = True
        code, result = self.invoke()
        self.assertEqual((code, result["stages"]["reference"]["status"]), (1, "failed"))
        self.assertIn("compared_positions", result["stages"]["reference"]["reason"])

    def test_only_the_005_frozen_audit_is_accepted(self):
        from types import SimpleNamespace
        args = SimpleNamespace(candidates=self.root, model_dir=self.root, retrieval_repo=self.root,
                               rewrite_run=self.root, cache_dir=self.root)
        (self.root / "run_config.json").write_bytes((matrix.REWRITE_DIR / "run_config.json").read_bytes())
        (self.root / "query-audit.jsonl").write_text('{"case_id":"wrong"}\n', encoding="utf-8")
        with (patch.object(matrix, "preflight", return_value=([], set(), {})), patch.object(matrix, "load_matrix"),
              patch.object(matrix, "verify_weights"), self.assertRaisesRegex(ValueError, "frozen #12")):
            matrix.inputs(args, self.source)
