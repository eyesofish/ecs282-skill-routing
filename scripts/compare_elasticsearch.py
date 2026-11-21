"""Issue #7: change only lexical retrieval; use the exact #6 frozen E5 top100."""
import json
from collections import Counter
import urllib.error
import urllib.request
from pathlib import Path

from skill_retrieval import Hybrid, QueryPolicy, load_records
from skill_retrieval.core import terms
from skill_retrieval.dense import file_hash, fingerprint, local_tokenizer
from scripts.compare_rrf import A, CONTROLS, FrozenRetriever, ROOT, prediction, read_controls, score, verify_snapshot
from scripts.local_elasticsearch import CLUSTER_NAME

OUTPUT = ROOT / ".cache/issue7"
CONFIG_PATH = ROOT / "experiments/elasticsearch_bm25.json"


class Elastic:
    def __init__(self, config):
        if config["url"] != "http://127.0.0.1:19200":
            raise ValueError("this experiment only permits its project-local loopback node")
        self.base, self.index = config["url"], config["index"]

    def request(self, method, path, value=None, ndjson=None):
        data = ndjson.encode("utf-8") if ndjson is not None else (json.dumps(value).encode() if value is not None else None)
        request = urllib.request.Request(self.base + path, data=data, method=method,
                                         headers={"Content-Type": "application/x-ndjson" if ndjson is not None else "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            # Preserve HTTPError for the expected GET-index 404; expose other errors.
            if error.code == 404:
                raise
            raise RuntimeError(method + " " + path + ": " + error.read().decode()[:8000]) from error

    def analyze(self, text):
        return [token["token"] for token in self.request("POST", "/" + self.index + "/_analyze",
                                                       {"analyzer": "standard", "text": text})["tokens"]]

    def query(self, text, config):
        return {"multi_match": dict(config["query"], query=text)}

    def search(self, text, config):
        result = self.request("POST", "/" + self.index + "/_search", {
            "size": config["depth"], "query": self.query(text, config), "sort": config["sort"],
            "track_total_hits": True})
        if result.get("timed_out") or result["_shards"]["failed"]:
            raise RuntimeError("partial Elasticsearch search")
        return [{"skill_id": hit["_source"]["skill_id"], "rank": rank, "score": hit["_score"], "metadata": {}}
                for rank, hit in enumerate(result["hits"]["hits"], 1)]


def refresh_and_count(es):
    es.request("POST", "/" + es.index + "/_refresh")
    return es.request("GET", "/" + es.index + "/_count")["count"]


def ensure_index(es, config, records, controls):
    meta = {"candidate_sha256": controls["identity"]["candidate_sha256"],
            "record_count": len(records), "config_sha256": file_hash(CONFIG_PATH)}
    try:
        existing = es.request("GET", "/" + es.index)
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        existing = None
    if existing is not None:
        if existing[es.index]["mappings"].get("_meta") != meta:
            raise ValueError("existing ES index has different identity; use another index name")
        count = refresh_and_count(es)
        if count == len(records):
            return meta
        if count > len(records):
            raise ValueError("ES candidate count mismatch: " + str(count))
    else:
        mappings = dict(config["mappings"], _meta=meta)
        es.request("PUT", "/" + es.index, {"settings": config["settings"], "mappings": mappings})
    # Create missing rows only. Re-indexing existing documents can change Lucene term statistics.
    for start in range(0, len(records), 500):
        lines = []
        for row in range(start, min(start + 500, len(records))):
            record = records[row]
            lines.extend([json.dumps({"create": {"_index": es.index, "_id": str(row)}}),
                          json.dumps({"skill_id": record["skill_id"], "row": row,
                                      "name": record["name"], "description": record["description"]}, ensure_ascii=False)])
        result = es.request("POST", "/_bulk", ndjson="\n".join(lines) + "\n")
        if result["errors"]:
            for item in result["items"]:
                outcome = item["create"]
                if outcome["status"] == 409 and outcome.get("error", {}).get("type") == "version_conflict_engine_exception":
                    continue  # This deterministic row was committed before the interruption.
                if outcome["status"] != 201:
                    raise RuntimeError("Elasticsearch bulk indexing failed: " + str(outcome))
        print("indexed", min(start + 500, len(records)), flush=True)
    count = refresh_and_count(es)
    if count != len(records):
        raise ValueError("ES candidate count mismatch: " + str(count))
    return meta


def direction(before, after):
    if before is None and after is None:
        return "outside_both_depths"
    if before is None:
        return "entered_depth"
    if after is None:
        return "left_depth"
    return "improved" if after < before else "regressed" if after > before else "unchanged"


def main():
    config = json.loads(CONFIG_PATH.read_text())
    es = Elastic(config)
    server = es.request("GET", "/")
    if (server.get("version", {}).get("number") != config["elasticsearch_version"]
            or server.get("cluster_name") != CLUSTER_NAME):
        raise ValueError("unexpected Elasticsearch version or cluster name on " + config["url"])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    verify_snapshot()
    controls = read_controls(CONTROLS)
    data_path = ROOT / ".cache/dataset/candidates.jsonl"
    assert file_hash(data_path) == controls["identity"]["candidate_sha256"]
    records = load_records(data_path)
    if len(records) != 79141:
        raise ValueError("expected 79,141 candidate records")
    policy = QueryPolicy(local_tokenizer(ROOT / ".models/multilingual-e5-base"))
    index_meta = ensure_index(es, config, records, controls)
    predictions = {name: [] for name in ("python-bm25", "elasticsearch-bm25", "python-rrf", "elasticsearch-rrf")}
    rankings, es_rankings = {}, []
    pool = {r["skill_id"] for r in records}
    for case in controls["cases"]:
        prepared = policy.prepare(case["query"])
        assert prepared.input_ids == case["input_ids"] and prepared.text == case["effective_query"]
        # Exact same final string and frozen E5 rank list; no encoder runs here.
        lexical = es.search(prepared.text, config)
        assert len(lexical) == 100 and all(h["score"] > 0 for h in lexical)
        assert len({h["skill_id"] for h in lexical}) == 100 and {h["skill_id"] for h in lexical} <= pool
        dense = FrozenRetriever(records, policy, case["e5_hits"], prepared.input_ids)
        python_sparse = FrozenRetriever(records, policy, case["bm25_hits"], prepared.input_ids)
        es_sparse = FrozenRetriever(records, policy, lexical, prepared.input_ids)
        methods = {"python-bm25": case["bm25_hits"], "elasticsearch-bm25": lexical,
                   "python-rrf": Hybrid(python_sparse, dense)._retrieve(prepared, 200),
                   "elasticsearch-rrf": Hybrid(es_sparse, dense)._retrieve(prepared, 200)}
        es_rankings.append({"case_id": case["case_id"], "hits": lexical})
        rankings[case["case_id"]] = methods
        for name, hits in methods.items():
            assert len({h["skill_id"] for h in hits}) == len(hits) and len(hits) >= 20
            predictions[name].append(prediction(case["case_id"], "rrf" if name.endswith("rrf") else "bm25", "issue7-" + name, hits))
    (OUTPUT / "es-rankings.json").write_text(json.dumps(es_rankings, indent=2) + "\n")
    # All predictions for all methods are finalized before gold enters this scorer subprocess.
    results = {name: score(rows, "issue7-" + name, A / "data/stage2/dev_no_history_cases.jsonl", OUTPUT)
               for name, rows in predictions.items()}
    per_case = []
    evaluated = {name: {r["case_id"]: r for r in report["per_case"]} for name, report in results.items()}
    for case in controls["cases"]:
        row = {"case_id": case["case_id"]}
        for label, before_name, after_name in (("lexical", "python-bm25", "elasticsearch-bm25"),
                                               ("fusion", "python-rrf", "elasticsearch-rrf")):
            before, after = evaluated[before_name][case["case_id"]], evaluated[after_name][case["case_id"]]
            b, a = before["first_core_rank"], after["first_core_rank"]
            row[label] = {"before_first_core_rank": b, "after_first_core_rank": a,
                          "before_depth": before["comparison_depth"], "after_depth": after["comparison_depth"],
                          "rank_gain": b - a if b is not None and a is not None else None, "direction": direction(b, a),
                          "changed_top20": [h["skill_id"] for h in rankings[case["case_id"]][before_name][:20]] !=
                                           [h["skill_id"] for h in rankings[case["case_id"]][after_name][:20]]}
        per_case.append(row)
    # Selection is descriptive only, after evaluation; missing ranks stay censored in output.
    def magnitude(row):
        gains = []
        for key in ("lexical", "fusion"):
            pair = row[key]
            before, after = pair["before_first_core_rank"], pair["after_first_core_rank"]
            if before is None and after is None:
                gains.append(0)
            elif before is None:
                gains.append(max(0, pair["before_depth"] + 1 - after))
            elif after is None:
                gains.append(max(0, pair["after_depth"] + 1 - before))
            else:
                gains.append(abs(before - after))
        return max(gains)
    selected = sorted(per_case, key=lambda row: (-magnitude(row), row["case_id"]))[:4]
    for wanted in ("improved", "regressed", "entered_depth"):
        candidates = [row for row in per_case if any(row[key]["direction"] == wanted for key in ("lexical", "fusion"))]
        if candidates and not any(row["case_id"] == candidates[0]["case_id"] for row in selected):
            selected.append(candidates[0])
    by_id = {r["skill_id"]: (i, r) for i, r in enumerate(records)}
    case_by_id = {r["case_id"]: r for r in controls["cases"]}
    analyses = []
    for row in selected:
        case = case_by_id[row["case_id"]]
        query_terms = set(terms(case["effective_query"]))
        es_query_tokens = es.analyze(case["effective_query"])
        es_query_terms = set(es_query_tokens)
        analysis = {"case_id": case["case_id"], "user_request": case["query"],
                    "effective_query": case["effective_query"], "query_info": case["query_info"],
                    "rank_comparison": row, "python_only_query_terms": sorted(query_terms - es_query_terms),
                    "es_only_query_terms": sorted(es_query_terms - query_terms),
                    "es_query_token_frequencies": dict(Counter(es_query_tokens)), "top1": {}}
        for name, hits in rankings[case["case_id"]].items():
            hit = hits[0]
            position, record = by_id[hit["skill_id"]]
            doc_text = record["name"] + "\n" + record["description"]
            top = {"skill_id": record["skill_id"], "name": record["name"], "description": record["description"],
                   "score": hit["score"], "python_matching_terms": sorted(query_terms & set(terms(doc_text))),
                   "es_matching_terms": sorted(es_query_terms & set(es.analyze(doc_text))),
                   "route_ranks": {route: next((h["rank"] for h in route_hits if h["skill_id"] == record["skill_id"]), None)
                                   for route, route_hits in (("python_bm25", case["bm25_hits"]),
                                                            ("elasticsearch_bm25", rankings[case["case_id"]]["elasticsearch-bm25"]),
                                                            ("e5", case["e5_hits"]))}}
            if name == "elasticsearch-bm25":
                top["explanation"] = es.request("POST", "/" + es.index + "/_explain/" + str(position),
                                                {"query": es.query(case["effective_query"], config)})["explanation"]
            analysis["top1"][name] = top
        analyses.append(analysis)
    stats = es.request("GET", "/" + es.index + "/_stats/store")
    jvm = next(iter(es.request("GET", "/_nodes/jvm")["nodes"].values()))["jvm"]
    summary = {"controls_identity": controls["identity"], "controls_sha256": file_hash(CONTROLS),
               "e5_rankings_sha256": fingerprint([r["e5_hits"] for r in controls["cases"]]),
               "query_encoding_performed": False, "server_version": server["version"],
               "jvm": {key: jvm.get(key) for key in ("version", "vm_name", "vm_version", "vm_vendor", "using_bundled_jdk")},
               "config": config, "index_identity": index_meta,
               "index_store_bytes": stats["_all"]["primaries"]["store"]["size_in_bytes"],
               "results": {name: {key: value[key] for key in ("complete", "counts", "aggregate")} for name, value in results.items()},
               "per_case": per_case, "selected_analyses": analyses}
    (OUTPUT / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"results": summary["results"], "selected_cases": [r["case_id"] for r in analyses]}, indent=2))


if __name__ == "__main__":
    main()
