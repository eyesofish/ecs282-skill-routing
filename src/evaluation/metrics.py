"""Dependency-free retrieval metrics matching the SkillRouter definitions."""

from __future__ import annotations

import math


METRIC_NAMES = ("Hit@1", "Hit@5", "MRR@20", "NDCG@10")


def hit_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    return 1.0 if any(skill_id in relevant_ids for skill_id in ranked_ids[:k]) else 0.0


def mrr_at_k(ranked_ids: list[str], relevant_ids: set[str], k: int) -> float:
    for index, skill_id in enumerate(ranked_ids[:k], start=1):
        if skill_id in relevant_ids:
            return 1.0 / index
    return 0.0


def dcg_at_k(relevances: list[float], k: int) -> float:
    return sum(
        relevance / math.log2(index + 2)
        for index, relevance in enumerate(relevances[:k])
    )


def ndcg_at_k(
    ranked_ids: list[str], relevance: dict[str, float], k: int
) -> float:
    observed = [float(relevance.get(skill_id, 0.0)) for skill_id in ranked_ids]
    ideal = sorted((float(value) for value in relevance.values()), reverse=True)
    ideal_dcg = dcg_at_k(ideal, k)
    return dcg_at_k(observed, k) / ideal_dcg if ideal_dcg > 0 else 0.0


def compute_metrics(
    ranked_ids: list[str],
    core_gt_ids: set[str],
    relevance: dict[str, float],
) -> dict[str, float]:
    """Compute the four metrics specified in the project proposal."""
    return {
        "Hit@1": hit_at_k(ranked_ids, core_gt_ids, 1),
        "Hit@5": hit_at_k(ranked_ids, core_gt_ids, 5),
        "MRR@20": mrr_at_k(ranked_ids, core_gt_ids, 20),
        "NDCG@10": ndcg_at_k(ranked_ids, relevance, 10),
    }


def zero_metrics() -> dict[str, float]:
    return {name: 0.0 for name in METRIC_NAMES}
