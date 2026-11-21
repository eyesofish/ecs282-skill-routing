import copy
import json
import math
import tempfile
import unittest
from functools import cached_property
from pathlib import Path
from unittest.mock import patch

import numpy as np

from skill_retrieval.core import BM25, Hybrid, QueryPolicy, adapt_records, load_records
from skill_retrieval.dense import CacheError, Dense, E5Encoder, build_cache, load_cache
from skill_retrieval.cli import benchmark


FIXTURES = Path(__file__).parent / "fixtures"


class CharacterTokenizer:
    """Test double ONLY: does not represent actual E5 tokenization."""
    def encode(self, text, add_special_tokens=False):
        return [ord(c) + 10 for c in text]

    def decode(self, ids, skip_special_tokens=True):
        return "".join(chr(i - 10) for i in ids)

    def num_special_tokens_to_add(self, pair=False):
        return 2

    def build_inputs_with_special_tokens(self, ids):
        return [1] + ids + [2]


class ToyEncoder:
    """Deterministic unit vectors, not E5 embeddings or real-data evidence."""
    dimension = 3
    batch_size = 2

    def __init__(self):
        self.signature = {"model": "TEST-ONLY", "revision": "test-v1", "batch_size": 2}
        self.batches = []
        self.query_calls = 0

    def vector(self, text):
        if "email" in text.lower():
            return [1, 0, 0]
        if "天气" in text:
            return [0, 0, 1]
        return [0, 1, 0]

    def encode_passages(self, texts):
        self.batches.append(len(texts))
        return np.array([self.vector(t) for t in texts], dtype=np.float32)

    def encode_query(self, prepared):
        self.query_calls += 1
        return np.array(self.vector(prepared.text), dtype=np.float32)


class RetrievalTests(unittest.TestCase):
    def setUp(self):
        self.records = load_records(FIXTURES / "skills.json")
        self.policy = QueryPolicy(CharacterTokenizer())
        self.encoder = ToyEncoder()
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        build_cache(self.records, self.encoder, self.cache)
        self.bm25 = BM25(self.records, self.policy)

    @cached_property
    def dense(self):
        # Open the mapping only for retrieval tests; cache tests need to replace the file.
        dense = Dense(self.records, self.policy, self.encoder, self.cache)
        self.addCleanup(delattr, dense, "vectors")
        return dense

    def test_mapping_and_typed_ids(self):
        rows = [{"id": 1, "title": "a", "body": "b"},
                {"id": "1", "title": "c", "body": "d"}]
        result = adapt_records(rows, {"skill_id": "id", "name": "title", "description": "body"})
        self.assertEqual([r["skill_id"] for r in result], [1, "1"])
        self.assertEqual(result[0]["metadata"], {})
        with self.assertRaises(ValueError):
            adapt_records([self.records[0], self.records[0]])
        for bad_id in (True, None, [], " "):
            with self.subTest(bad_id=bad_id), self.assertRaises(ValueError):
                adapt_records([dict(self.records[0], skill_id=bad_id)])
        with self.assertRaises(ValueError):
            adapt_records([{"skill_id": 1, "name": "missing description"}])

    def test_jsonl(self):
        path = self.cache / "fixture.jsonl"
        path.write_text("\n".join(json.dumps(r) for r in self.records), encoding="utf-8")
        self.assertEqual(load_records(path), self.records)

    def test_bm25_ranking_tie_and_short_results(self):
        hits = self.bm25.retrieve("email", 20)
        self.assertEqual([h["skill_id"] for h in hits], ["mail", "mail-copy", 7, "7"])
        self.assertEqual([h["rank"] for h in hits], [1, 2, 3, 4])
        self.assertEqual(hits[0]["score"], hits[1]["score"])
        self.assertEqual(hits[0]["metadata"], self.records[0]["metadata"])
        self.assertEqual(self.bm25.retrieve("weather")[0]["skill_id"], 7)
        self.assertEqual(self.bm25.retrieve("天气")[0]["skill_id"], "7")
        self.assertEqual([h["score"] for h in self.bm25.retrieve("absentword")], [0] * 4)

    def test_bm25_numeric_score(self):
        records = adapt_records([
            {"skill_id": "a", "name": "x", "description": "x"},
            {"skill_id": "b", "name": "x", "description": "y"},
            {"skill_id": "c", "name": "z", "description": "y"},
        ])
        hits = BM25(records, self.policy).retrieve("x")
        idf = math.log(1 + 1.5 / 2.5)
        self.assertEqual([h["skill_id"] for h in hits], ["a", "b", "c"])
        self.assertAlmostEqual(hits[0]["score"], idf * 2 * 2.5 / 3.5)
        self.assertAlmostEqual(hits[1]["score"], idf)

    def test_dense_order_and_id_alignment(self):
        self.assertEqual(self.encoder.batches, [2, 2])
        self.assertIsInstance(self.dense.vectors, np.memmap)
        hits = self.dense.retrieve("email", 20)
        self.assertEqual([h["skill_id"] for h in hits], ["mail", "mail-copy", 7, "7"])
        self.assertEqual([h["score"] for h in hits], [1, 1, 0, 0])
        self.assertEqual(self.dense.retrieve("天气", 1)[0]["skill_id"], "7")
        self.assertEqual(self.encoder.query_calls, 2)

    def test_rrf_scores_one_based_and_candidate_union(self):
        hybrid = Hybrid(self.bm25, self.dense)
        hits = hybrid.retrieve("email")
        self.assertEqual([h["skill_id"] for h in hits], ["mail", "mail-copy", 7, "7"])
        self.assertAlmostEqual(hits[0]["score"], 2 / 61)
        self.assertAlmostEqual(hits[1]["score"], 2 / 62)
        self.assertAlmostEqual(hits[2]["score"], 1 / 63)
        with patch.object(self.bm25, "_retrieve", wraps=self.bm25._retrieve) as sparse_call, \
                patch.object(self.dense, "_retrieve", wraps=self.dense._retrieve) as dense_call, \
                patch.object(self.policy, "prepare", wraps=self.policy.prepare) as prepare:
            hybrid.retrieve("email", 1)
            self.assertEqual(sparse_call.call_args.args[1], 100)
            self.assertEqual(dense_call.call_args.args[1], 100)
            self.assertEqual(prepare.call_count, 1)

    def test_rrf_tie_uses_corpus_order(self):
        left = [{"skill_id": "mail", "rank": 1, "score": 2}, {"skill_id": 7, "rank": 2, "score": 1}]
        right = [{"skill_id": 7, "rank": 1}, {"skill_id": "mail", "rank": 2}]
        with patch.object(self.bm25, "_retrieve", return_value=left), \
                patch.object(self.dense, "_retrieve", return_value=right):
            hits = Hybrid(self.bm25, self.dense).retrieve("x")
        self.assertEqual([h["skill_id"] for h in hits], ["mail", 7])
        self.assertEqual(hits[0]["score"], hits[1]["score"])

    def test_hybrid_cutoff_default_twenty_and_large_top_k(self):
        records = [{"skill_id": i, "name": "email", "description": "email", "metadata": {}}
                   for i in range(130)]
        build_cache(records, self.encoder, self.cache, force=True)
        dense = Dense(records, self.policy, self.encoder, self.cache)
        self.addCleanup(delattr, dense, "vectors")
        hybrid = Hybrid(BM25(records, self.policy), dense)
        self.assertEqual(len(hybrid.retrieve("email")), 20)
        hits = hybrid.retrieve("email", 200)
        self.assertEqual([h["skill_id"] for h in hits], list(range(100)))
        self.assertAlmostEqual(hits[-1]["score"], 2 / 160)

    def test_hybrid_rejects_misaligned_indexes(self):
        other = BM25(self.records[::-1], self.policy)
        with self.assertRaises(ValueError):
            Hybrid(other, self.dense)
        other = BM25(self.records, QueryPolicy(CharacterTokenizer()))
        with self.assertRaises(ValueError):
            Hybrid(other, self.dense)

    def test_empty_and_top_k(self):
        for retriever in (self.bm25, self.dense, Hybrid(self.bm25, self.dense)):
            for query in ("", " \n\t"):
                self.assertEqual(retriever.retrieve(query), [])
            self.assertEqual(retriever.retrieve("email", 0), [])
            for top_k in (-1, 1.5, True):
                with self.assertRaises(ValueError):
                    retriever.retrieve("email", top_k)
            with self.assertRaises(TypeError):
                retriever.retrieve(None)
        self.assertEqual(self.encoder.query_calls, 0)

    def test_token_boundary_prefix_and_specials(self):
        # This test tokenizer uses seven characters for 'query: ' plus two specials.
        for length, before, after, truncated in [(246, 255, 255, False),
                                                  (247, 256, 256, False),
                                                  (248, 257, 256, True)]:
            prepared = self.policy.prepare("x" * length)
            self.assertEqual(prepared.info, {"tokens_before": before, "tokens_after": after,
                                             "truncated": truncated, "budget": 256})
            self.assertEqual(len(prepared.input_ids), after)
            self.assertEqual(prepared.input_ids[0], 1)
            self.assertEqual(prepared.input_ids[-1], 2)
        self.assertEqual(len(self.policy.prepare("天" * 248).input_ids), 256)
        self.assertTrue(all(h["score"] == 0 for h in self.bm25.retrieve("x" * 247 + " email")))

    def test_cache_content_order_ids_metadata_and_settings_invalidation(self):
        variants = [self.records[::-1]]
        for key, value in [("skill_id", "changed"), ("description", "changed"),
                           ("name", "changed"), ("metadata", {"changed": True})]:
            changed = copy.deepcopy(self.records)
            changed[0][key] = value
            variants.append(changed)
        for records in variants:
            with self.assertRaises(CacheError):
                load_cache(records, self.encoder, self.cache)
        for key in ("model", "revision", "batch_size", "pooling", "passage_budget", "model_files"):
            encoder = ToyEncoder()
            encoder.signature[key] = "changed"
            with self.subTest(setting=key), self.assertRaises(CacheError):
                load_cache(self.records, encoder, self.cache)

    def test_cache_corruption_and_missing_manifest(self):
        path = self.cache / "vectors.f32"
        data = bytearray(path.read_bytes())
        data[0] ^= 1
        path.write_bytes(data)
        with self.assertRaises(CacheError):
            load_cache(self.records, self.encoder, self.cache)
        path.write_bytes(b"short")
        with self.assertRaises(CacheError):
            load_cache(self.records, self.encoder, self.cache)
        (self.cache / "manifest.json").unlink()
        with self.assertRaises(CacheError):
            load_cache(self.records, self.encoder, self.cache)

    def test_cache_failed_rebuild_preserves_previous_cache(self):
        with patch.object(self.encoder, "encode_passages", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError):
                build_cache(self.records, self.encoder, self.cache, force=True)
        self.assertEqual(load_cache(self.records, self.encoder, self.cache).shape, (4, 3))
        self.assertEqual(sorted(p.name for p in self.cache.iterdir()), ["manifest.json", "vectors.f32"])

    def test_invalid_vectors_rejected(self):
        for vector in ([0, 0, 0], [float("nan"), 0, 0], [2, 0, 0]):
            with patch.object(self.encoder, "encode_query", return_value=vector):
                with self.assertRaises(ValueError):
                    self.dense.retrieve("email")

    def test_empty_corpus(self):
        build_cache([], self.encoder, self.cache, force=True)
        dense = Dense([], self.policy, self.encoder, self.cache)
        bm25 = BM25([], self.policy)
        self.assertEqual(Hybrid(bm25, dense).retrieve("email"), [])

    def test_benchmark_reports_samples_and_encodes_every_query(self):
        report = benchmark(self.dense, ["email", "weather"], repeats=3, warmup=1)
        self.assertEqual(report["sample_count"], 6)
        self.assertEqual(report["warmup_calls"], 2)
        self.assertEqual(self.encoder.query_calls, 8)
        self.assertGreaterEqual(report["p95_ms"], report["p50_ms"])
        self.assertEqual(len(report["samples"]), 6)
        with self.assertRaises(ValueError):
            benchmark(self.dense, [])

    def test_e5_passage_prefix_batching_and_budget_without_model(self):
        # Exercise production orchestration while replacing ONLY tokenizer/model execution.
        calls = []

        def tokenizer(texts, **kwargs):
            calls.append((texts, kwargs))
            return {"rows": len(texts)}

        encoder = E5Encoder.__new__(E5Encoder)
        encoder.tokenizer, encoder.batch_size, encoder.dimension = tokenizer, 2, 3
        encoder._encode = lambda inputs: np.tile([1., 0., 0.], (inputs["rows"], 1))
        vectors = encoder.encode_passages(["a", "b", "c"])
        self.assertEqual(vectors.shape, (3, 3))
        self.assertEqual([c[0] for c in calls], [["passage: a", "passage: b"], ["passage: c"]])
        self.assertTrue(all(c[1]["max_length"] == 512 and c[1]["truncation"] for c in calls))

    def test_e5_query_keeps_prepared_ids_without_retokenizing(self):
        prepared = self.policy.prepare("天气" * 200)
        calls = []

        class PadOnlyTokenizer:
            def pad(self, inputs, **kwargs):
                calls.append(inputs)
                return inputs

        encoder = E5Encoder.__new__(E5Encoder)
        encoder.tokenizer = PadOnlyTokenizer()
        encoder._encode = lambda inputs: np.array([[1., 0., 0.]])
        np.testing.assert_array_equal(encoder.encode_query(prepared), [1, 0, 0])
        self.assertEqual(calls[0]["input_ids"], [prepared.input_ids])
        self.assertEqual(calls[0]["attention_mask"], [[1] * 256])


if __name__ == "__main__":
    unittest.main()
