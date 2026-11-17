"""Local-only model/cache operations and reproducible latency measurements."""
import argparse
import importlib.metadata
import json
import os
import platform
import time
from pathlib import Path

import numpy as np

from .core import BM25, Hybrid, QueryPolicy, load_records
from .dense import Dense, E5Encoder, build_cache, local_tokenizer


def timed(call):
    start = time.perf_counter()
    value = call()
    return value, time.perf_counter() - start


def environment():
    versions = {}
    for name in ("numpy", "torch", "transformers"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    return {"python": platform.python_version(), "platform": platform.platform(),
            "machine": platform.machine(), "processor": platform.processor(),
            "cpu_count": os.cpu_count(), "packages": versions,
            "thread_environment": {k: os.environ.get(k) for k in
                                   ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")}}


def benchmark(retriever, queries, repeats=5, warmup=2, top_k=20):
    if not queries or not all(isinstance(q, str) and q.strip() for q in queries):
        raise ValueError("benchmark queries must be a nonempty array of nonblank final texts")
    if repeats < 1 or warmup < 1:
        raise ValueError("repeats and warmup must be positive")
    for _ in range(warmup):
        for query in queries:
            retriever.retrieve(query, top_k)
    samples = []
    for _ in range(repeats):
        for query in queries:
            hits, seconds = timed(lambda: retriever.retrieve(query, top_k))
            samples.append({"latency_ms": seconds * 1000, "results": len(hits),
                            "query_info": dict(retriever.last_query_info)})
    latencies = [s["latency_ms"] for s in samples]
    return {"sample_count": len(samples), "unique_input_count": len(set(queries)),
            "query_count": len(queries), "repeats": repeats,
            "warmup_calls": warmup * len(queries), "top_k": top_k,
            "p50_ms": float(np.percentile(latencies, 50)),
            "p95_ms": float(np.percentile(latencies, 95)),
            "percentile_method": "linear", "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["build-cache", "retrieve", "benchmark"])
    parser.add_argument("--data", required=True)
    parser.add_argument("--field-map", help="JSON object mapping canonical names to source fields")
    parser.add_argument("--model-dir", required=True, help="already-downloaded local E5 snapshot")
    parser.add_argument("--revision", help="immutable 40-character Hugging Face model commit")
    parser.add_argument("--cache", default=".cache/skill-retrieval")
    parser.add_argument("--method", choices=["bm25", "e5", "rrf"], default="rrf")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--query")
    parser.add_argument("--queries", help="JSON array of final query strings for benchmarking")
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--rebuild-cache", action="store_true", help="explicitly rebuild before benchmark/retrieval")
    parser.add_argument("--output", help="save JSON report as well as printing it")
    args = parser.parse_args()
    if args.threads <= 0:
        parser.error("--threads must be positive")
    needs_dense = args.command == "build-cache" or args.method != "bm25"
    if needs_dense and not args.revision:
        parser.error("--revision is required for E5/cache operations")
    if args.top_k < 0:
        parser.error("--top-k must be nonnegative")
    if args.command == "retrieve" and args.query is None:
        parser.error("retrieve requires --query (final retrieval text)")
    if args.command == "benchmark" and not args.queries:
        parser.error("benchmark requires --queries")
    timings = {"offline_skill_encoding_and_cache_write_s": None}
    mapping = json.loads(args.field_map) if args.field_map else None
    records, timings["dataset_load_s"] = timed(lambda: load_records(args.data, mapping))
    tokenizer, timings["tokenizer_load_s"] = timed(lambda: local_tokenizer(args.model_dir))
    policy = QueryPolicy(tokenizer)
    encoder = None
    if needs_dense:
        import torch
        torch.set_num_threads(args.threads)
        encoder, timings["model_load_and_fingerprint_s"] = timed(
            lambda: E5Encoder(args.model_dir, args.revision, args.batch_size, args.device, tokenizer))
    if args.command == "build-cache" or args.rebuild_cache:
        if encoder is None:
            parser.error("--rebuild-cache requires e5 or rrf")
        built, timings["cache_build_or_reuse_s"] = timed(
            lambda: build_cache(records, encoder, args.cache, force=args.rebuild_cache))
        timings["offline_skill_encoding_and_cache_write_s"] = None if built["reused"] else timings["cache_build_or_reuse_s"]
        timings["offline_skill_encoding_s"] = None if built["reused"] else built["skill_encoding_s"]
        timings["cache_reused"] = built["reused"]
    report = {"environment": environment(), "timings_s": timings,
              "dataset_rows": len(records), "method": args.method,
              "encoder": encoder.signature if encoder else None,
              "device": args.device, "model_dir": args.model_dir}
    if args.command != "build-cache":
        bm25 = dense = None
        if args.method in ("bm25", "rrf"):
            bm25, timings["bm25_index_s"] = timed(lambda: BM25(records, policy))
        if needs_dense:
            dense, timings["dense_cache_validation_and_load_s"] = timed(
                lambda: Dense(records, policy, encoder, args.cache))
        retriever = Hybrid(bm25, dense) if args.method == "rrf" else (bm25 if args.method == "bm25" else dense)
        if args.command == "retrieve":
            hits, seconds = timed(lambda: retriever.retrieve(args.query, args.top_k))
            report.update(results=hits, query_info=retriever.last_query_info, query_latency_ms=seconds * 1000)
        else:
            queries = json.loads(Path(args.queries).read_text(encoding="utf-8"))
            if not isinstance(queries, list):
                parser.error("--queries must contain a JSON array")
            report["benchmark"] = benchmark(retriever, queries, args.repeats, args.warmup, args.top_k)
    output = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False)
    if args.output:
        Path(args.output).write_text(output + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
