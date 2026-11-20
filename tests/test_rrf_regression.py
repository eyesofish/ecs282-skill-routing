"""Issue #6: use real BM25 with a deliberately fixed semantic ranking."""
import unittest

from skill_retrieval.core import BM25, Hybrid, QueryPolicy, Retriever, adapt_records
from test_retrieval import CharacterTokenizer


class FixedDense(Retriever):
    def __init__(self, records, policy, scores=None):
        self.records, self.policy = records, policy
        self.hits = [{"skill_id": records[i]["skill_id"], "rank": rank,
                      "score": scores[rank - 1] if scores else 1 / rank, "metadata": {}}
                     for rank, i in enumerate(range(100, 200), 1)]

    def _retrieve(self, prepared, top_k):
        return self.hits[:top_k]


class RRFRegressionTests(unittest.TestCase):
    def setUp(self):
        self.records = adapt_records([{"skill_id": f"skill-{i:03}", "name": "alpha", "description": "beta"}
                                      for i in range(200)])
        self.policy = QueryPolicy(CharacterTokenizer())

    def test_zero_lexical_matches_preserve_semantic_ranking(self):
        sparse = BM25(self.records, self.policy)
        dense = FixedDense(self.records, self.policy)
        lexical = sparse.retrieve("zznomatchzz", 100)
        self.assertEqual(len(lexical), 100)  # Standalone BM25 keeps its contract.
        self.assertTrue(all(hit["score"] == 0 for hit in lexical))
        fused = Hybrid(sparse, dense).retrieve("zznomatchzz")
        self.assertEqual([hit["skill_id"] for hit in fused], [f"skill-{i:03}" for i in range(100, 120)])
        for rank, hit in enumerate(fused, 1):
            self.assertAlmostEqual(hit["score"], 1 / (60 + rank))

    def test_fewer_than_100_matches_only_positive_hits_contribute(self):
        for i in (5, 150):
            self.records[i]["name"] = "zzmatchzz"
        sparse = BM25(self.records, self.policy)
        dense = FixedDense(self.records, self.policy)
        lexical = sparse.retrieve("zzmatchzz", 100)
        positive = [hit for hit in lexical if hit["score"] > 0]
        self.assertEqual([hit["skill_id"] for hit in positive], ["skill-005", "skill-150"])
        self.assertEqual(len(lexical), 100)
        expected = {hit["skill_id"]: 1 / (60 + hit["rank"]) for hit in dense.hits}
        for hit in positive:
            expected[hit["skill_id"]] = expected.get(hit["skill_id"], 0) + 1 / (60 + hit["rank"])
        fused = Hybrid(sparse, dense).retrieve("zzmatchzz", 200)
        self.assertEqual(set(hit["skill_id"] for hit in fused), set(expected))
        for hit in fused:
            self.assertAlmostEqual(hit["score"], expected[hit["skill_id"]])
        self.assertEqual([hit["skill_id"] for hit in fused],
                         sorted(expected, key=lambda sid: (-expected[sid], int(sid.split("-")[1]))))

    def test_zero_or_negative_dense_similarity_still_gets_rank_credit(self):
        sparse = BM25(self.records, self.policy)
        dense = FixedDense(self.records, self.policy, scores=[-i for i in range(100)])
        fused = Hybrid(sparse, dense).retrieve("zznomatchzz")
        self.assertEqual([hit["skill_id"] for hit in fused], [f"skill-{i:03}" for i in range(100, 120)])
        self.assertAlmostEqual(fused[0]["score"], 1 / 61)


if __name__ == "__main__":
    unittest.main()
