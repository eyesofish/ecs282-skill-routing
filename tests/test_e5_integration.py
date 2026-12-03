"""Opt-in real E5 tests. No downloads; see docs/retrieval-validation.md."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from skill_retrieval import BM25, Hybrid, QueryPolicy, load_records
from skill_retrieval.core import document
from skill_retrieval.dense import CacheError, Dense, E5Encoder, build_cache, load_cache, local_tokenizer


ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = os.environ.get("SKILL_E5_MODEL_DIR")
REVISION = os.environ.get("SKILL_E5_REVISION")


@unittest.skipUnless(MODEL_DIR and REVISION, "opt-in local real E5 model/revision not configured")
class RealE5Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import torch
        torch.set_num_threads(2)
        cls.tokenizer = local_tokenizer(MODEL_DIR)
        cls.policy = QueryPolicy(cls.tokenizer)
        cls.encoder = E5Encoder(MODEL_DIR, REVISION, batch_size=2, tokenizer=cls.tokenizer)
        cls.records = load_records(ROOT / "tests/fixtures/skills.json")
        cache_parent = ROOT / ".cache/tmp"
        cache_parent.mkdir(parents=True, exist_ok=True)
        cls.temp = tempfile.TemporaryDirectory(dir=cache_parent)
        cls.cache = Path(cls.temp.name)
        build_cache(cls.records, cls.encoder, cls.cache)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_real_255_256_257_token_boundaries(self):
        seen = set()
        for repeats in range(1, 260):
            text = "a " * repeats
            prepared = self.policy.prepare(text)
            before = prepared.info["tokens_before"]
            if before not in (255, 256, 257):
                continue
            seen.add(before)
            native = self.tokenizer("query: " + text, truncation=True, max_length=256)["input_ids"]
            self.assertEqual(prepared.input_ids, native)
            self.assertEqual(prepared.info["tokens_after"], min(before, 256))
            self.assertEqual(prepared.info["truncated"], before > 256)
        self.assertEqual(seen, {255, 256, 257})
        self.assertEqual(self.tokenizer.num_special_tokens_to_add(pair=False), 2)

    def test_multilingual_query_ids_and_encoding(self):
        for text in ("查询天气", "write an email", "查天气 " * 200):
            prepared = self.policy.prepare(text)
            native = self.tokenizer("query: " + text, truncation=True, max_length=256)["input_ids"]
            self.assertEqual(prepared.input_ids, native)
            vector = self.encoder.encode_query(prepared)
            self.assertEqual(vector.shape, (768,))
            self.assertTrue(np.isfinite(vector).all())
            self.assertAlmostEqual(float(np.linalg.norm(vector)), 1, places=5)

    def test_passage_prefix_and_512_token_budget(self):
        observed = []
        forward = self.encoder.model.forward

        def capture(*args, **kwargs):
            observed.append(kwargs["input_ids"].cpu().tolist())
            return forward(*args, **kwargs)

        text = "hello " * 600
        with patch.object(self.encoder.model, "forward", side_effect=capture):
            self.encoder.encode_passages([text])
        native = self.tokenizer("passage: " + text, truncation=True, max_length=512)["input_ids"]
        self.assertEqual(observed, [[native]])
        self.assertEqual(len(native), 512)

    def test_batch_padding_pooling_and_normalization(self):
        texts = ["email", "查询明天天气预报以及温度", "write a longer message to a colleague"]
        batched = self.encoder.encode_passages(texts)
        singles = np.vstack([self.encoder.encode_passages([text])[0] for text in texts])
        np.testing.assert_allclose(batched, singles, rtol=1e-4, atol=2e-6)
        np.testing.assert_allclose(np.linalg.norm(batched, axis=1), 1, atol=1e-5)
        # Independent reference: single unpadded sequence, ordinary mean pooling.
        torch = self.encoder.torch
        inputs = self.tokenizer("passage: " + texts[0], return_tensors="pt")
        with torch.inference_mode():
            hidden = self.encoder.model(**inputs).last_hidden_state[0]
            pooled = hidden.mean(dim=0).float()
            reference = (pooled / torch.linalg.vector_norm(pooled)).numpy()
        np.testing.assert_allclose(batched[0], reference, rtol=1e-4, atol=2e-6)

    def test_real_cache_roundtrip_and_id_alignment(self):
        loaded = load_cache(self.records, self.encoder, self.cache)
        self.assertIsInstance(loaded, np.memmap)
        self.assertEqual(loaded.shape, (4, 768))
        expected = self.encoder.encode_passages([document(r) for r in self.records])
        np.testing.assert_allclose(loaded, expected, atol=1e-6)
        for rows in (self.records[::-1], [dict(self.records[0], skill_id=999)] + self.records[1:]):
            with self.assertRaises(CacheError):
                load_cache(rows, self.encoder, self.cache)
        changed = copy.copy(self.encoder)
        changed.signature = dict(self.encoder.signature, revision="0" * 40)
        with self.assertRaises(CacheError):
            load_cache(self.records, changed, self.cache)

    def test_three_methods_contract_and_rrf(self):
        sparse = BM25(self.records, self.policy)
        dense = Dense(self.records, self.policy, self.encoder, self.cache)
        hybrid = Hybrid(sparse, dense)
        for query in ("write email", "weather forecast", "查询天气"):
            outputs = [index.retrieve(query) for index in (sparse, dense, hybrid)]
            for index, hits in zip((sparse, dense, hybrid), outputs):
                self.assertTrue(hits)
                self.assertLessEqual(len(hits), 4)
                self.assertEqual([h["rank"] for h in hits], list(range(1, len(hits) + 1)))
                self.assertEqual([h["score"] for h in hits], sorted([h["score"] for h in hits], reverse=True))
                for hit in hits:
                    self.assertEqual(set(hit), {"skill_id", "rank", "score", "metadata"})
                self.assertFalse(index.last_query_info["truncated"])
            typed = lambda value: (type(value).__name__, value)
            sums = {}
            for source, hits in enumerate(outputs[:2]):
                for hit in hits:
                    if source == 0 and hit["score"] <= 0:
                        continue
                    key = typed(hit["skill_id"])
                    sums[key] = sums.get(key, 0) + 1 / (60 + hit["rank"])
            for hit in outputs[2]:
                self.assertAlmostEqual(hit["score"], sums[typed(hit["skill_id"])])
            self.assertEqual({typed(h["skill_id"]) for h in outputs[1]},
                             {typed(r["skill_id"]) for r in self.records})

    def test_empty_queries_do_not_encode(self):
        sparse = BM25(self.records, self.policy)
        dense = Dense(self.records, self.policy, self.encoder, self.cache)
        with patch.object(self.encoder, "encode_query", side_effect=AssertionError("empty query encoded")):
            for index in (sparse, dense, Hybrid(sparse, dense)):
                self.assertEqual(index.retrieve(" \n\t"), [])
                self.assertEqual(index.retrieve("weather", 0), [])


if __name__ == "__main__":
    unittest.main()
