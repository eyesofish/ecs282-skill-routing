"""Full-pool dev-only Query Only evaluation and warmed sequential latency benchmark.

Gold paths are passed only to A's scorer subprocess, never opened here.
"""
import json
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
import torch

from skill_retrieval import BM25, Hybrid, QueryPolicy, load_records
from skill_retrieval.cli import benchmark, environment, timed
from skill_retrieval.dense import Dense, E5Encoder, build_cache, file_hash, local_tokenizer
from skill_retrieval.experiments import load_dev_cases, query_only_predictions, write_jsonl
from scripts.build_full_cache import MODEL_REVISION
from scripts.run_stage1 import score
from scripts.snapshot_teammates import A_COMMIT, C_COMMIT

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / ".cache/teammates/a"


def main():
    torch.set_num_threads(6)
    output = ROOT / ".cache/full-dev"
    output.mkdir(parents=True, exist_ok=True)
    timings = {}
    candidate_path = ROOT / ".cache/dataset/candidates.jsonl"
    manifest = json.loads((A / "data/manifests/eval_core_hard.json").read_text())
    assert file_hash(candidate_path) == manifest["output"]["sha256"]
    records, timings["dataset_load_s"] = timed(lambda: load_records(candidate_path))
    assert len(records) == 79141
    tokenizer, timings["tokenizer_load_s"] = timed(lambda: local_tokenizer(ROOT / ".models/multilingual-e5-base"))
    policy = QueryPolicy(tokenizer)
    encoder, timings["model_load_and_hash_s"] = timed(lambda: E5Encoder(
        ROOT / ".models/multilingual-e5-base", MODEL_REVISION, batch_size=32, tokenizer=tokenizer))
    sparse, timings["bm25_index_s"] = timed(lambda: BM25(records, policy))
    # A new interpreter loads the completed disk cache. Any passage encoding here is a failure.
    with patch.object(encoder, "encode_passages", side_effect=AssertionError("cache load re-encoded passages")):
        reused, timings["build_command_reuse_validation_s"] = timed(lambda: build_cache(records, encoder, ROOT / ".cache/full-e5"))
        assert reused["reused"] is True
        dense, timings["cache_validation_and_load_s"] = timed(lambda: Dense(records, policy, encoder, ROOT / ".cache/full-e5"))
    retrievers = {"bm25": sparse, "e5": dense, "rrf": Hybrid(sparse, dense)}
    cases_path = A / "data/stage2/dev_no_history_cases.jsonl"
    cases = load_dev_cases(cases_path)
    assert len(cases) == 15
    pool = {record["skill_id"] for record in records}
    methods = {}
    for method, retriever in retrievers.items():
        predictions, audit = query_only_predictions(retriever, cases, method, "b-dev-query-only-" + method + "-v2")
        for prediction in predictions:
            ids = prediction["ranked_skill_ids"]
            assert prediction["status"] == "success" and len(ids) == 20 == len(set(ids)) and set(ids) <= pool
        prediction_path = output / (method + "-predictions.jsonl")
        write_jsonl(prediction_path, predictions)
        write_jsonl(output / (method + "-query-audit.jsonl"), audit)
        evaluation = score(cases_path, prediction_path, A / "data/stage2/dev_gold.jsonl", output / (method + "-evaluation.json"))
        queries = [case["current_request"] for case in cases]
        if method != "bm25":
            torch.set_num_threads(6)
        measured = benchmark(retriever, queries, repeats=5, warmup=2, top_k=20)
        lengths = [item["tokens_before"] for item in audit]
        measured["query_lengths"] = {"unit": "E5 tokens including query prefix and special tokens",
                                     "min": min(lengths), "max": max(lengths),
                                     "p50": float(np.percentile(lengths, 50)),
                                     "truncation_count": sum(item["truncated"] for item in audit),
                                     "truncation_rate": sum(item["truncated"] for item in audit) / len(audit)}
        measured["scope"] = "prepare final query, score all candidates, rank and construct results"
        if method in ("e5", "rrf"):
            measured["scope"] += "; includes E5 query encoding and synchronous CPU output"
        if method == "rrf":
            measured["scope"] += "; includes BM25 top100 + E5 top100 + RRF fusion"
        (output / (method + "-benchmark.json")).write_text(json.dumps(measured, indent=2) + "\n")
        methods[method] = {"complete": evaluation["complete"], "counts": evaluation["counts"],
                           "aggregate": evaluation["aggregate"],
                           "benchmark": {k: v for k, v in measured.items() if k != "samples"}}
        print(method, json.dumps(methods[method]), flush=True)
    summary = {"a_commit": A_COMMIT, "c_commit": C_COMMIT, "dataset": manifest["dataset"],
               "candidate_sha256": manifest["output"]["sha256"], "pool_size": len(records),
               "cache_load_without_passage_encoding": True, "build_reused_without_passage_encoding": True,
               "environment": environment(),
               "torch_threads": torch.get_num_threads(), "encoder": encoder.signature,
               "initialization_timings_s": timings, "methods": methods,
               "strategy": "query_only", "split": "dev", "go_call_verified": False}
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print("Full dev comparison complete", flush=True)


if __name__ == "__main__":
    main()
