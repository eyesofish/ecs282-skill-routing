import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from skill_retrieval import BM25, QueryPolicy, adapt_records, load_records
from skill_retrieval.api import SkillSearch
from skill_retrieval.dense import CacheError, build_cache, load_cache
from skill_retrieval.experiments import load_dev_cases, query_only_predictions
from test_retrieval import CharacterTokenizer, ToyEncoder


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.records = load_records(Path(__file__).parent / "fixtures/skills.json")
        self.policy = QueryPolicy(CharacterTokenizer())
        self.search = SkillSearch(self.records, self.policy)

    def test_python_request_response_and_shared_preprocessor(self):
        response = self.search.request({"request_id": "demo", "query": "email", "method": "bm25", "top_k": 20})
        self.assertEqual(response["status"], "ok")
        self.assertEqual(response["pool_size"], 4)
        self.assertEqual(response["ranked_skill_ids"], ["mail", "mail-copy", 7, "7"])
        self.assertEqual(response["effective_query"], "email")
        self.assertEqual(response["query_tokens_after"], self.search.prepare_query("email")["query_tokens_after"])
        self.assertGreaterEqual(response["retrieval_latency_ms"], 0)

    def test_explicit_errors(self):
        for request in (None, {}, {"request_id": "x", "query": ""},
                        {"request_id": "x", "query": "email", "top_k": 0},
                        {"request_id": "x", "query": "email", "top_k": True},
                        {"request_id": "x", "query": "email", "method": "hybrid"},
                        {"request_id": "x", "query": "email", "method": "e5"}):
            response = self.search.request(request)
            self.assertEqual(response["status"], "error")
            self.assertEqual(response["error"]["code"], "invalid_request")
        with patch.object(self.search.methods["bm25"], "retrieve", side_effect=RuntimeError("backend failed")):
            response = self.search.request({"request_id": "x", "query": "email"})
            self.assertEqual(response["error"]["code"], "retrieval_failed")
        with patch.object(self.search.methods["bm25"], "retrieve", side_effect=ValueError("non-finite model vector")):
            response = self.search.request({"request_id": "x", "query": "email"})
            self.assertEqual(response["error"]["code"], "retrieval_failed")

    def test_body_preserved_but_not_used_as_rank_feature_or_id_prefix(self):
        records = adapt_records([
            {"skill_id": "gt/not-relevant", "name": "other", "description": "other", "body": "email"},
            {"skill_id": "ordinary/relevant", "name": "email", "description": "email", "body": "other"},
        ])
        self.assertEqual(records[0]["body"], "email")
        hits = BM25(records, self.policy).retrieve("email")
        self.assertEqual(hits[0]["skill_id"], "ordinary/relevant")
        self.assertEqual(hits[1]["score"], 0)
        with self.assertRaises(ValueError):
            adapt_records([dict(records[0], body=42)])

    def test_reuse_without_encoding_and_body_invalidation(self):
        encoder = ToyEncoder()
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            first = build_cache(self.records, encoder, tmp)
            self.assertFalse(first["reused"])
            with patch.object(encoder, "encode_passages", side_effect=AssertionError("must reuse")):
                second = build_cache(self.records, encoder, tmp)
                self.assertTrue(second["reused"])
            changed = [dict(self.records[0], body="changed")] + self.records[1:]
            with self.assertRaises(CacheError):
                load_cache(changed, encoder, tmp)
            with self.assertRaises(CacheError):
                build_cache(changed, encoder, tmp)
            with patch("skill_retrieval.dense.TEXT_SPEC", {"fields": ["body"]}):
                with self.assertRaises(CacheError):
                    load_cache(self.records, encoder, tmp)

    def test_answer_free_query_only_and_a_prediction_format(self):
        cases = [{"schema_version": "1.0", "case_id": "do-not-index-this", "task_id": "neither-this",
                  "condition_id": "no-history", "current_request": "email", "history": [], "split": "dev"}]
        retriever = self.search.methods["bm25"]
        with patch.object(retriever, "retrieve", wraps=retriever.retrieve) as call:
            predictions, audit = query_only_predictions(retriever, cases, "bm25", "test-run")
        call.assert_called_once_with("email", top_k=20)
        self.assertEqual(set(predictions[0]), {"schema_version", "run_id", "case_id", "strategy", "method", "status", "ranked_skill_ids"})
        self.assertEqual(predictions[0]["schema_version"], "1.0")
        self.assertEqual(predictions[0]["status"], "success")
        self.assertEqual(audit[0]["effective_query"], "email")
        with patch.object(retriever, "retrieve", side_effect=RuntimeError("failed")):
            failures, _ = query_only_predictions(retriever, cases, "bm25", "test-run")
        self.assertEqual(failures[0]["ranked_skill_ids"], [])
        self.assertEqual(failures[0]["error"], "failed")

    def test_dev_only_no_answer_inputs(self):
        base = {"schema_version": "1.0", "case_id": "x", "current_request": "email", "split": "dev"}
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            path = Path(tmp) / "cases.jsonl"
            for records in ([dict(base, split="test")], [dict(base, core_gt_ids=["mail"])], [base, base]):
                path.write_text("\n".join(json.dumps(r) for r in records))
                with self.assertRaises(ValueError):
                    load_dev_cases(path)
            path.write_text(json.dumps(base))
            self.assertEqual(load_dev_cases(path), [base])


if __name__ == "__main__":
    unittest.main()
