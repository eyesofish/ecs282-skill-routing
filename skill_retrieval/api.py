"""Person B's in-process interface. C owns the Go/Python transport."""
import time

from .core import BM25, Hybrid, QueryPolicy, load_records
from .dense import Dense, E5Encoder, local_tokenizer


class SkillSearch:
    def __init__(self, records, policy, encoder=None, cache_dir=None):
        self.records, self.policy = records, policy
        self.methods = {"bm25": BM25(records, policy)}
        if encoder is not None:
            dense = Dense(records, policy, encoder, cache_dir)
            self.methods.update(e5=dense, rrf=Hybrid(self.methods["bm25"], dense))

    @classmethod
    def from_paths(cls, candidates, model_dir, revision=None, cache_dir=None, batch_size=32, device="cpu", num_threads=6):
        import torch
        if isinstance(num_threads, bool) or not isinstance(num_threads, int) or num_threads <= 0:
            raise ValueError("num_threads must be a positive integer")
        torch.set_num_threads(num_threads)
        records = load_records(candidates)
        tokenizer = local_tokenizer(model_dir)
        policy = QueryPolicy(tokenizer)
        encoder = E5Encoder(model_dir, revision, batch_size, device, tokenizer) if cache_dir else None
        return cls(records, policy, encoder, cache_dir)

    def prepare_query(self, query):
        prepared = self.policy.prepare(query)
        return {"effective_query": prepared.text, "input_ids": prepared.input_ids,
                "query_tokens_before": prepared.info["tokens_before"],
                "query_tokens_after": prepared.info["tokens_after"],
                "truncated": prepared.info["truncated"]}

    def search(self, query, method="bm25", top_k=20):
        if method not in self.methods:
            raise ValueError("unsupported or uninitialized method: " + str(method))
        if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
            raise ValueError("top_k must be a positive integer")
        start = time.perf_counter()
        retriever = self.methods[method]
        hits = retriever.retrieve(query, top_k)
        elapsed = (time.perf_counter() - start) * 1000
        if not hits:
            raise ValueError("empty query or candidate pool")
        return {"ranked_skill_ids": [hit["skill_id"] for hit in hits],
                "effective_query": retriever.last_effective_query,
                "query_tokens_before": retriever.last_query_info["tokens_before"],
                "query_tokens_after": retriever.last_query_info["tokens_after"],
                "truncated": retriever.last_query_info["truncated"],
                "pool_size": len(self.records), "retrieval_latency_ms": elapsed}

    def request(self, request):
        request_id = request.get("request_id") if isinstance(request, dict) else None
        try:
            if not isinstance(request, dict) or not isinstance(request_id, str) or not request_id.strip():
                raise ValueError("request requires a nonblank request_id")
            query, method, top_k = request["query"], request.get("method", "bm25"), request.get("top_k", 20)
            if not isinstance(query, str) or not query.strip():
                raise ValueError("query must be nonblank final text")
            if method not in self.methods:
                raise ValueError("unsupported or uninitialized method: " + str(method))
            if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k <= 0:
                raise ValueError("top_k must be a positive integer")
        except (ValueError, TypeError, KeyError) as error:
            return {"request_id": request_id, "status": "error",
                    "error": {"code": "invalid_request", "message": str(error)}}
        try:
            result = self.search(query, method, top_k)
            return dict(request_id=request_id, status="ok", **result)
        except Exception as error:
            return {"request_id": request_id, "status": "error",
                    "error": {"code": "retrieval_failed", "message": str(error)}}
