from __future__ import annotations

import math
import unittest

from src.evaluation.metrics import compute_metrics, dcg_at_k


class MetricsTest(unittest.TestCase):
    def test_rank_one_relevant_skill(self) -> None:
        metrics = compute_metrics(
            ["relevant", "other"], {"relevant"}, {"relevant": 3}
        )
        self.assertEqual(metrics["Hit@1"], 1.0)
        self.assertEqual(metrics["Hit@5"], 1.0)
        self.assertEqual(metrics["MRR@20"], 1.0)
        self.assertEqual(metrics["NDCG@10"], 1.0)

    def test_first_relevant_skill_at_rank_five(self) -> None:
        ranking = ["a", "b", "c", "d", "relevant"]
        metrics = compute_metrics(ranking, {"relevant"}, {"relevant": 3})
        self.assertEqual(metrics["Hit@1"], 0.0)
        self.assertEqual(metrics["Hit@5"], 1.0)
        self.assertEqual(metrics["MRR@20"], 0.2)

    def test_no_relevant_skill_in_top_twenty(self) -> None:
        ranking = [f"other-{index}" for index in range(25)] + ["relevant"]
        metrics = compute_metrics(ranking, {"relevant"}, {"relevant": 3})
        self.assertEqual(metrics["Hit@1"], 0.0)
        self.assertEqual(metrics["Hit@5"], 0.0)
        self.assertEqual(metrics["MRR@20"], 0.0)
        self.assertEqual(metrics["NDCG@10"], 0.0)

    def test_ndcg_uses_linear_graded_relevance(self) -> None:
        metrics = compute_metrics(
            ["grade-one", "grade-three"],
            {"grade-three"},
            {"grade-three": 3, "grade-one": 1},
        )
        observed = 1 / math.log2(2) + 3 / math.log2(3)
        ideal = 3 / math.log2(2) + 1 / math.log2(3)
        self.assertAlmostEqual(metrics["NDCG@10"], observed / ideal)
        self.assertAlmostEqual(dcg_at_k([1, 3], 10), observed)

    def test_multiple_core_skills_accepts_first_matching_skill(self) -> None:
        metrics = compute_metrics(
            ["other", "core-b", "core-a"],
            {"core-a", "core-b"},
            {"core-a": 3, "core-b": 2},
        )
        self.assertEqual(metrics["Hit@1"], 0.0)
        self.assertEqual(metrics["Hit@5"], 1.0)
        self.assertEqual(metrics["MRR@20"], 0.5)
        self.assertGreater(metrics["NDCG@10"], 0.0)
        self.assertLess(metrics["NDCG@10"], 1.0)


if __name__ == "__main__":
    unittest.main()
