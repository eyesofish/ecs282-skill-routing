"""Answer-free Python integration helpers; gold labels are never loaded here."""
import json
from pathlib import Path


def load_dev_cases(path):
    cases = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
    seen = set()
    if not cases:
        raise ValueError("case file is empty")
    for case in cases:
        if not isinstance(case, dict) or case.get("split") != "dev" or case.get("schema_version") != "1.0":
            raise ValueError("only A's version 1.0 dev cases are supported by this experiment")
        if not isinstance(case.get("case_id"), str) or not case["case_id"] or case["case_id"] in seen:
            raise ValueError("blank or duplicate case_id")
        seen.add(case["case_id"])
        if not isinstance(case.get("current_request"), str) or not case["current_request"].strip():
            raise ValueError("current_request must be nonblank text")
        if set(case) & {"core_gt_ids", "gt_skill_ids", "relevance", "skill_names", "gold", "answer"}:
            raise ValueError("answer fields must not appear in retrieval cases")
    return cases


def query_only_predictions(retriever, cases, method, run_id):
    if method not in ("bm25", "e5", "rrf") or not run_id:
        raise ValueError("invalid method/run_id")
    predictions, audit = [], []
    for case in cases:
        prediction = {"schema_version": "1.0", "run_id": run_id, "case_id": case["case_id"],
                      "strategy": "query_only", "method": method}
        try:
            # The only case field passed into retrieval is current_request.
            hits = retriever.retrieve(case["current_request"], top_k=20)
            if not hits:
                raise ValueError("retrieval returned no candidates")
            if [hit["rank"] for hit in hits] != list(range(1, len(hits) + 1)):
                raise ValueError("retrieval returned inconsistent ranks")
            if [hit["score"] for hit in hits] != sorted((hit["score"] for hit in hits), reverse=True):
                raise ValueError("retrieval scores are not ordered")
            prediction.update(status="success", ranked_skill_ids=[h["skill_id"] for h in hits])
            audit.append({"case_id": case["case_id"], "effective_query": retriever.last_effective_query,
                          **retriever.last_query_info})
        except Exception as error:
            prediction.update(status="error", ranked_skill_ids=[], error=str(error) or type(error).__name__)
        predictions.append(prediction)
    return predictions, audit


def write_jsonl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", encoding="utf-8") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
