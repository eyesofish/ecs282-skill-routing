"""Evaluation subprocess: A computes metrics; add first-core rank diagnostics only.

Gold is opened only here, after all retrieval predictions have been finalized.
"""
import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("snapshot", "cases", "gold", "predictions", "candidates", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.snapshot.resolve()))
    from src.evaluation.evaluate_predictions import candidate_ids, evaluate_run, keyed_records, read_jsonl
    cases = keyed_records(args.cases, "case_id")
    gold = keyed_records(args.gold, "task_id")
    predictions = [row for _, row in read_jsonl(args.predictions)]
    report = evaluate_run(cases, gold, predictions, candidate_ids(args.candidates))
    by_case = {row["case_id"]: row for row in predictions}
    for row in report["per_case"]:
        prediction = by_case.get(row["case_id"], {})
        ranking = prediction.get("ranked_skill_ids", [])
        correct = set(gold[cases[row["case_id"]]["task_id"]]["core_gt_ids"])
        first = next(((rank, skill_id) for rank, skill_id in enumerate(ranking, 1) if skill_id in correct), None)
        row["comparison_depth"] = len(ranking)
        row["first_core_rank"] = first[0] if first else None
        row["first_core_skill_id"] = first[1] if first else None
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps({"complete": report["complete"], "counts": report["counts"], "aggregate": report["aggregate"]}))
    raise SystemExit(0 if report["complete"] else 1)


if __name__ == "__main__":
    main()
