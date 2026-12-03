import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


def id_key(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("skill_id must be a string or integer, not boolean")
    if isinstance(value, str) and not value.strip():
        raise ValueError("skill_id cannot be blank")
    return type(value).__name__, value


def adapt_records(records, field_map=None):
    mapping = {k: k for k in ("skill_id", "name", "description", "body", "metadata")}
    if field_map:
        if set(field_map) - set(mapping):
            raise ValueError("unknown canonical field in mapping")
        mapping.update(field_map)
    result, seen = [], set()
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("each skill must be a JSON object")
        try:
            item = {k: row[mapping[k]] for k in ("skill_id", "name", "description")}
        except KeyError as exc:
            raise ValueError("missing mapped field: " + str(exc)) from exc
        key = id_key(item["skill_id"])
        if key in seen:
            raise ValueError("duplicate skill_id: " + repr(item["skill_id"]))
        seen.add(key)
        if not all(isinstance(item[k], str) for k in ("name", "description")):
            raise ValueError("name and description must be strings")
        item["body"] = row.get(mapping["body"], "")
        if not isinstance(item["body"], str):
            raise ValueError("body must be a string")
        item["metadata"] = row.get(mapping["metadata"], {})
        if not isinstance(item["metadata"], dict):
            raise ValueError("metadata must be a JSON object")
        # Snapshot JSON values and reject NaN/Infinity before cache hashing.
        item["metadata"] = json.loads(json.dumps(item["metadata"], ensure_ascii=False, allow_nan=False))
        result.append(item)
    return result


def load_records(path, field_map=None):
    path = Path(path)
    with path.open(encoding="utf-8") as stream:
        if path.suffix.lower() == ".jsonl":
            return adapt_records((json.loads(line) for line in stream if line.strip()), field_map)
        else:
            rows = json.load(stream)
    if not isinstance(rows, list):
        raise ValueError("dataset must be a JSON array or JSONL records")
    return adapt_records(rows, field_map)


def document(record):
    return record["name"] + "\n" + record["description"]


TEXT_SPEC = {"fields": ["name", "description"], "separator": "\n", "body_indexed": False,
             "bm25_document_truncation": None, "e5_document_tokens": 512}


@dataclass
class PreparedQuery:
    text: str
    input_ids: list
    info: dict
    empty: bool


class QueryPolicy:
    budget = 256

    def __init__(self, tokenizer):
        self.tokenizer = tokenizer
        if tokenizer.num_special_tokens_to_add(pair=False) >= self.budget:
            raise ValueError("special tokens exceed query budget")

    def prepare(self, query):
        if not isinstance(query, str):
            raise TypeError("query must be final retrieval text (str)")
        raw = self.tokenizer.encode("query: " + query, add_special_tokens=False)
        special = self.tokenizer.num_special_tokens_to_add(pair=False)
        kept = raw[: self.budget - special]
        ids = self.tokenizer.build_inputs_with_special_tokens(kept)
        if len(ids) != len(kept) + special or len(ids) > self.budget:
            raise ValueError("tokenizer special token accounting is inconsistent")
        text = self.tokenizer.decode(kept, skip_special_tokens=True).strip()
        if text.startswith("query:"):
            text = text[len("query:"):].lstrip()
        return PreparedQuery(text, ids, {
            "tokens_before": len(raw) + special,
            "tokens_after": len(ids), "truncated": len(kept) < len(raw),
            "budget": self.budget,
        }, not query.strip())


def validate_top_k(top_k):
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 0:
        raise ValueError("top_k must be a nonnegative integer")


def ranked(records, scores, top_k):
    ordered = sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))[:top_k]
    return [{"skill_id": records[i]["skill_id"], "rank": rank,
             "score": float(score), "metadata": records[i]["metadata"]}
            for rank, (i, score) in enumerate(ordered, 1)]


def terms(text):
    return re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff]|[^\W_\u3400-\u4dbf\u4e00-\u9fff]+", text.casefold())


class Retriever:
    def retrieve(self, query, top_k=20):
        validate_top_k(top_k)
        prepared = self.policy.prepare(query)
        self.last_query_info = prepared.info
        self.last_effective_query = prepared.text
        if prepared.empty or top_k == 0:
            return []
        return self._retrieve(prepared, top_k)


class BM25(Retriever):
    def __init__(self, records, policy):
        self.records = adapt_records(records)
        self.policy = policy
        self.last_query_info = None
        self.postings = defaultdict(list)
        self.lengths = []
        for i, record in enumerate(self.records):
            counts = Counter(terms(document(record)))
            self.lengths.append(sum(counts.values()))
            for term, frequency in counts.items():
                self.postings[term].append((i, frequency))
        self.average_length = sum(self.lengths) / max(1, len(self.records))

    def _retrieve(self, prepared, top_k):
        scores = defaultdict(float)
        n = len(self.records)
        for term in sorted(set(terms(prepared.text))):
            postings = self.postings.get(term, ())
            idf = math.log(1 + (n - len(postings) + .5) / (len(postings) + .5))
            for i, tf in postings:
                norm = 1.5 * (.25 + .75 * self.lengths[i] / (self.average_length or 1))
                scores[i] += idf * tf * 2.5 / (tf + norm)
        # Zero scores are real BM25 scores. Fill by corpus order, without ID features.
        if len(scores) < min(top_k, n):
            for i in range(n):
                scores.setdefault(i, 0.0)
                if len(scores) >= min(top_k, n):
                    break
        return ranked(self.records, scores, top_k)


class Hybrid(Retriever):
    def __init__(self, bm25, dense):
        if bm25.records != dense.records:
            raise ValueError("hybrid indexes must have identical corpus content/order")
        if bm25.policy is not dense.policy:
            raise ValueError("hybrid indexes must share the same query policy")
        self.records, self.policy = bm25.records, bm25.policy
        self.bm25, self.dense = bm25, dense
        self.last_query_info = None
        self.positions = {id_key(r["skill_id"]): i for i, r in enumerate(self.records)}

    def _retrieve(self, prepared, top_k):
        scores = defaultdict(float)
        for retriever in (self.bm25, self.dense):
            for hit in retriever._retrieve(prepared, 100):
                # Standalone BM25 pads top_k with zeros; those are not lexical matches.
                if retriever is self.bm25 and hit["score"] <= 0:
                    continue
                scores[self.positions[id_key(hit["skill_id"])]] += 1 / (60 + hit["rank"])
        return ranked(self.records, scores, top_k)
