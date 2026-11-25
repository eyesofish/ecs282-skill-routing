"""Real Query Only + BM25 over A's whole pinned candidate library, then A scoring."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from skill_retrieval import BM25, QueryPolicy, load_records
from skill_retrieval.dense import file_hash, local_tokenizer
from skill_retrieval.experiments import load_dev_cases, query_only_predictions, write_jsonl
from scripts.snapshot_teammates import A_COMMIT

ROOT = Path(__file__).resolve().parents[1]
A = ROOT / ".cache/teammates/a"


def score(cases, predictions, gold, output):
    # With python -m, cwd precedes PYTHONPATH. Launch from the selected A
    # snapshot so an importable current evaluator cannot replace the pin.
    snapshot = A.resolve()
    cases, predictions, gold, output = (Path(path).resolve() for path in (cases, predictions, gold, output))
    env = dict(os.environ, PYTHONPATH=str(snapshot))
    subprocess.run([sys.executable, "-m", "src.evaluation.evaluate_predictions", "--cases", str(cases),
                    "--gold", str(gold), "--predictions", str(predictions),
                    "--candidates", str((ROOT / ".cache/dataset/candidates.jsonl").resolve()),
                    "--output", str(output)], env=env, cwd=snapshot, check=True)
    return json.loads(output.read_text(encoding="utf-8"))


def main():
    start = time.perf_counter()
    data = ROOT / ".cache/dataset/candidates.jsonl"
    manifest = json.loads((A / "data/manifests/eval_core_hard.json").read_text())
    assert file_hash(data) == manifest["output"]["sha256"]
    records = load_records(data)
    assert len(records) == 79141
    policy = QueryPolicy(local_tokenizer(ROOT / ".models/multilingual-e5-base"))
    retriever = BM25(records, policy)
    cases_path = A / "data/stage1/dev_cases.jsonl"
    cases = load_dev_cases(cases_path)
    assert len(cases) == 5
    predictions, audit = query_only_predictions(retriever, cases, "bm25", "b-stage1-bm25-v2")
    output = ROOT / ".cache/stage1-bm25"
    write_jsonl(output / "predictions.jsonl", predictions)
    write_jsonl(output / "query-audit.jsonl", audit)
    result = score(cases_path, output / "predictions.jsonl", A / "data/stage1/dev_gold.jsonl", output / "evaluation.json")
    report = {"a_commit": A_COMMIT, "pool_size": len(records), "elapsed_s": time.perf_counter() - start,
              "complete": result["complete"], "counts": result["counts"], "aggregate": result["aggregate"]}
    (output / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
