"""Issue #6 controls and before/after comparison; frozen inputs also serve #7."""
import importlib.util
import json
import math
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from skill_retrieval import BM25, Hybrid, QueryPolicy, load_records
from skill_retrieval.dense import Dense, E5Encoder, file_hash, fingerprint, local_tokenizer
from skill_retrieval.experiments import load_dev_cases, write_jsonl
from scripts.build_full_cache import MODEL_REVISION
from scripts.snapshot_teammates import A_COMMIT

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "ab3cc1941dbd99dd80769b7ef60fbcd7ac09884a"
A = ROOT / ".cache/teammates/a"
OUTPUT = ROOT / ".cache/issue6"
CONTROLS = ROOT / ".cache/issue6/controls.json"


def read_controls(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_controls(path, controls):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(controls, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


class FrozenRetriever:
    def __init__(self, records, policy, hits, expected_ids):
        self.records, self.policy, self.hits, self.expected_ids = records, policy, hits, expected_ids

    def _retrieve(self, prepared, top_k):
        if prepared.input_ids != self.expected_ids:
            raise ValueError("frozen ranking queried with different effective token IDs")
        return self.hits[:top_k]


def score(predictions, name, cases_path, output_dir=OUTPUT):
    path = output_dir / (name + "-predictions.jsonl")
    report_path = output_dir / (name + "-evaluation.json")
    write_jsonl(path, predictions)
    subprocess.run([sys.executable, "-m", "scripts.score_diagnostics", "--snapshot", str(A),
                    "--cases", str(cases_path), "--gold", str(A / "data/stage2/dev_gold.jsonl"),
                    "--predictions", str(path), "--candidates", str(ROOT / ".cache/dataset/candidates.jsonl"),
                    "--output", str(report_path)], cwd=ROOT, check=True)
    return json.loads(report_path.read_text())


def prediction(case_id, method, name, hits):
    return {"schema_version": "1.0", "run_id": "b-" + name + "-dev", "case_id": case_id,
            "strategy": "query_only", "method": method, "status": "success",
            "ranked_skill_ids": [hit["skill_id"] for hit in hits]}


def verify_snapshot():
    # Compare trusted artifacts to the baseline Git object; do not parse gold here.
    paths = ("src/evaluation/evaluate_predictions.py", "src/evaluation/metrics.py",
             "data/stage2/dev_no_history_cases.jsonl", "data/stage2/dev_gold.jsonl")
    for path in paths:
        expected = subprocess.check_output(["git", "rev-parse", A_COMMIT + ":" + path], cwd=ROOT, text=True).strip()
        actual = subprocess.check_output(["git", "hash-object", str(A / path)], cwd=ROOT, text=True).strip()
        if actual != expected:
            raise ValueError("pinned A snapshot changed: " + path)


def main():
    import torch
    OUTPUT.mkdir(parents=True, exist_ok=True)
    verify_snapshot()
    torch.set_num_threads(6)
    baseline_source = subprocess.check_output(["git", "show", BASELINE + ":skill_retrieval/core.py"], cwd=ROOT)
    baseline_path = OUTPUT / "baseline_core.py"
    baseline_path.write_bytes(baseline_source)
    spec = importlib.util.spec_from_file_location("issue6_baseline_core", baseline_path)
    old = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = old
    spec.loader.exec_module(old)
    manifest = json.loads((A / "data/manifests/eval_core_hard.json").read_text())
    data_path = ROOT / ".cache/dataset/candidates.jsonl"
    assert file_hash(data_path) == manifest["output"]["sha256"]
    records = load_records(data_path)
    assert len(records) == 79141
    policy = QueryPolicy(local_tokenizer(ROOT / ".models/multilingual-e5-base"))
    sparse = BM25(records, policy)
    baseline_sparse = old.BM25(records, policy)
    cases_path = A / "data/stage2/dev_no_history_cases.jsonl"
    cases = load_dev_cases(cases_path)
    assert len(cases) == 15
    encoder = E5Encoder(ROOT / ".models/multilingual-e5-base", MODEL_REVISION, batch_size=32, tokenizer=policy.tokenizer)
    with patch.object(encoder, "encode_passages", side_effect=AssertionError("no skill re-encoding")):
        dense = Dense(records, policy, encoder, ROOT / ".cache/full-e5")
    identity = {"baseline_commit": BASELINE, "a_commit": A_COMMIT,
                "candidate_sha256": manifest["output"]["sha256"], "pool_size": len(records),
                "cases_sha256": file_hash(cases_path), "encoder": encoder.signature,
                "vector_sha256": file_hash(ROOT / ".cache/full-e5/vectors.f32"),
                "rrf_k": 60, "retrieval_depth": 100, "metric_depths": [1, 5, 20, 10]}
    existing = read_controls(CONTROLS) if CONTROLS.exists() else None
    if existing and existing["identity"] != identity:
        raise ValueError("controls identity changed; choose a separate experiment directory")
    frozen_cases = []
    old_predictions, new_predictions, bm25_predictions, e5_predictions = [], [], [], []
    evidence = []
    pool = {r["skill_id"] for r in records}
    for number, case in enumerate(cases):
        prepared = policy.prepare(case["current_request"])
        lexical_hits = sparse._retrieve(prepared, 100)
        assert lexical_hits == baseline_sparse._retrieve(prepared, 100)
        if existing:
            frozen = existing["cases"][number]
            assert frozen["case_id"] == case["case_id"] and frozen["input_ids"] == prepared.input_ids
            assert frozen["bm25_hits"] == lexical_hits
            dense_hits = frozen["e5_hits"]
        else:
            dense_hits = dense._retrieve(prepared, 100)
        frozen = {"case_id": case["case_id"], "query": case["current_request"], "effective_query": prepared.text,
                  "input_ids": prepared.input_ids, "query_info": prepared.info, "bm25_hits": lexical_hits, "e5_hits": dense_hits}
        frozen_cases.append(frozen)
        locked_sparse = FrozenRetriever(records, policy, lexical_hits, prepared.input_ids)
        locked_dense = FrozenRetriever(records, policy, dense_hits, prepared.input_ids)
        before = old.Hybrid(locked_sparse, locked_dense)._retrieve(prepared, 200)
        after = Hybrid(locked_sparse, locked_dense)._retrieve(prepared, 200)
        for hits in (before, after):
            assert len(hits) >= 20 and len({h["skill_id"] for h in hits}) == len(hits)
            assert {h["skill_id"] for h in hits} <= pool
        for predictions, method, name, hits in ((old_predictions, "rrf", "issue6-before", before),
                                               (new_predictions, "rrf", "issue6-after", after),
                                               (bm25_predictions, "bm25", "issue6-bm25-control", lexical_hits),
                                               (e5_predictions, "e5", "issue6-e5-control", dense_hits)):
            predictions.append(prediction(case["case_id"], method, name, hits))
        evidence.append({"case_id": case["case_id"], "lexical_positive_in_top100": sum(h["score"] > 0 for h in lexical_hits),
                         "changed_full_ranking_or_scores": before != after,
                         "changed_top20_ids": [h["skill_id"] for h in before[:20]] != [h["skill_id"] for h in after[:20]]})
    controls = {"identity": identity, "cases": frozen_cases}
    write_controls(CONTROLS, controls)
    results = {name: score(rows, name, cases_path) for name, rows in
               (("before", old_predictions), ("after", new_predictions), ("bm25-control", bm25_predictions), ("e5-control", e5_predictions))}
    historical = json.loads(subprocess.check_output(["git", "show", BASELINE + ":reports/person_b/full-dev.json"], cwd=ROOT))
    for label, method in (("before", "rrf"), ("bm25-control", "bm25"), ("e5-control", "e5")):
        for metric, expected in historical["methods"][method]["aggregate"].items():
            assert math.isclose(results[label]["aggregate"][metric], expected, abs_tol=1e-12), (label, metric)
    before_by_case = {r["case_id"]: r for r in results["before"]["per_case"]}
    after_by_case = {r["case_id"]: r for r in results["after"]["per_case"]}
    for row in evidence:
        before = before_by_case[row["case_id"]]["first_core_rank"]
        after = after_by_case[row["case_id"]]["first_core_rank"]
        row.update(first_core_rank_before=before, first_core_rank_after=after,
                   rank_change=(before - after) if before is not None and after is not None else None,
                   before_depth=before_by_case[row["case_id"]]["comparison_depth"],
                   after_depth=after_by_case[row["case_id"]]["comparison_depth"])
    summary = {"identity": identity, "frozen_controls_sha256": file_hash(CONTROLS),
               "e5_rankings_sha256": fingerprint([r["e5_hits"] for r in frozen_cases]),
               "baseline_all_four_metrics_reproduced": True,
               "results": {name: {key: value[key] for key in ("complete", "counts", "aggregate")} for name, value in results.items()},
               "changed_case_count": sum(r["changed_full_ranking_or_scores"] for r in evidence),
               "changed_top20_case_count": sum(r["changed_top20_ids"] for r in evidence), "per_case": evidence}
    (OUTPUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
