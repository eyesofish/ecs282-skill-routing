import json
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts.integration.dev105_cache import verify_weights
from scripts.integration.dev105_reference import compare_cell, main


class Search:
    def __init__(self):
        self.seen = []

    def search(self, raw, *, method, top_k):
        self.seen.append((raw, method, top_k))
        return {"effective_query": raw.strip().lower(), "query_tokens_before": 18,
                "query_tokens_after": 18, "truncated": False, "pool_size": 100,
                "ranked_skill_ids": [f"{method}-{i}" for i in range(20)]}


class DirectReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.search = Search()
        self.queries = {"test": "  Δ E5  "}
        self.pred = dict(case_id="test", strategy="query_rewriting", method="e5", status="success",
                         ranked_skill_ids=[f"e5-{i}" for i in range(20)])
        self.audit = dict(case_id="test", status="success", effective_query="δ e5", query_tokens_before=18,
                          query_tokens_after=18, truncated=False, pool_size=100,
                          rewrite={"query": self.queries["test"]})

    def compare(self, strategy="query_rewriting"):
        for name, value in (("predictions", self.pred), ("query-audit", self.audit)):
            (self.path / f"{name}.jsonl").write_text(json.dumps(value) + "\n", encoding="utf-8")
        return compare_cell(self.search, "e5", strategy, self.queries, self.path, StringIO())

    def test_replay_uses_original_query_and_all_positions(self):
        report = self.compare()
        self.assertEqual((report["status"], report["compared_positions"]), ("passed", 20))
        self.assertEqual(self.search.seen, [("  Δ E5  ", "e5", 20)])

    def test_swapped_ranks_and_changed_raw_query_fail(self):
        self.pred["ranked_skill_ids"][-2:] = ["e5-19", "e5-18"]
        self.audit["rewrite"]["query"] = "δ e5"
        self.audit["effective_query"] = "wrong"
        report = self.compare()
        self.assertEqual((report["status"], report["mismatch_count"]), ("failed", 2))
        reasons = report["differences"]
        self.assertEqual(reasons[1]["first_different_rank"], 19)
        self.assertEqual(reasons[2]["different_audit_fields"], ["effective_query"])
        self.assertIn("frozen", reasons[0]["reason"])

    def test_method_specific_window_text_cannot_replace_reference_input(self):
        self.pred["strategy"] = "fixed_window"
        self.audit["window"] = {"assembled_query": "E5"}
        self.assertEqual(self.compare("fixed_window")["status"], "failed")

    def test_labels_and_partial_rankings_are_rejected(self):
        self.pred["ranked_skill_ids"].pop()
        with self.assertRaisesRegex(ValueError, "20 distinct IDs"):
            self.compare()
        self.pred["method"] = "rrf"
        with self.assertRaisesRegex(ValueError, "method"):
            self.compare()

    def test_weight_file_identity_is_required(self):
        weight = self.path / "model.safetensors"
        weight.write_bytes(b"abc")
        with self.assertRaisesRegex(ValueError, "weights SHA-256"):
            verify_weights(self.path)
        expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        with patch("scripts.integration.dev105_cache.WEIGHTS_SHA256", expected):
            self.assertEqual(verify_weights(self.path), expected)

    def test_duplicate_standalone_run_preserves_reference_evidence(self):
        report = self.path / "reference-parity.json"
        report.write_text('{"status":"passed"}', encoding="utf-8")
        flags = []
        for option in ("output-dir", "cases", "rewrite-run", "retrieval-repo", "model-dir", "candidates", "cache-dir"):
            flags += ["--" + option, str(self.path)]
        self.assertEqual(main(flags), 1)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8")), {"status": "passed"})
