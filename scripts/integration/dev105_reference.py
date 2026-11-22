"""Independently replay the nine Go runs through B's public Python search interface."""
import argparse
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.integration.dev105_cache import encoder_settings
from scripts.integration.dev105_comparison import index_rows
from scripts.integration.dev15_inputs import TOKENIZER_REVISION
from scripts.integration.run_dev105_bm25 import STRATEGIES, load_matrix
from scripts.integration.run_dev15_bm25 import write_json
from src.analysis.analyze_runs import METHOD_ORDER

AUDIT_FIELDS = ("effective_query", "query_tokens_before", "query_tokens_after", "truncated", "pool_size")


def compare_cell(search, method, strategy, queries, folder, stream):
    predictions = index_rows(folder / "predictions.jsonl", queries)
    audits = index_rows(folder / "query-audit.jsonl", queries)
    errors = []
    rank_mismatches = 0
    positions = 0
    for key, raw_query in queries.items():
        audit, prediction = audits[key], predictions[key]
        if strategy == "fixed_window" and audit["window"]["assembled_query"] != raw_query:
            errors.append({"case_id": key, "reason": "raw window differs across retrieval methods"})
        if strategy == "query_rewriting" and audit["rewrite"]["query"] != raw_query:
            errors.append({"case_id": key, "reason": "raw query differs from frozen DeepSeek response"})
        if (prediction["method"], prediction["strategy"], prediction["status"], audit["status"]) != (
                method, strategy, "success", "success"):
            raise ValueError(f"{folder}: invalid strategy, method or status for {key}")
        direct = search.search(raw_query, method=method, top_k=20)
        ids, reported = direct["ranked_skill_ids"], prediction["ranked_skill_ids"]
        if (not isinstance(ids, list) or len(ids) != 20 or len(set(ids)) != 20
                or not isinstance(reported, list) or len(reported) != 20 or len(set(reported)) != 20):
            raise ValueError(f"{folder}: expected 20 distinct IDs for {key} on both interfaces")
        print(json.dumps({"case_id": key, "strategy": strategy, "method": method, "ranked_skill_ids": ids},
                         ensure_ascii=False, allow_nan=False), file=stream)
        different = [i for i, (a, b) in enumerate(zip(reported, ids, strict=True)) if a != b]
        positions += len(ids)
        if different:
            i = different[0]
            rank_mismatches += len(different)
            errors.append({"case_id": key, "first_different_rank": i + 1,
                           "runner_id": reported[i], "direct_id": ids[i]})
        fields = [name for name in AUDIT_FIELDS if audit[name] != direct[name]]
        if fields:
            errors.append({"case_id": key, "different_audit_fields": fields})
    return {"status": "failed" if errors else "passed", "compared_cases": len(queries),
            "compared_positions": positions, "mismatch_count": rank_mismatches, "differences": errors}


def verify_reference(out, cases_path, rewrite_dir, retrieval_repo, model_dir, candidates, cache_dir):
    ids = load_matrix(cases_path, ROOT / "data/stage2/dev_no_history_cases.jsonl")
    expected = dict.fromkeys(ids)
    cases = index_rows(cases_path, expected)
    saved = index_rows(rewrite_dir / "query-audit.jsonl", expected)
    fixed = index_rows(out / "bm25/fixed_window/runner/query-audit.jsonl", expected)
    # All methods must receive the same raw strategy output. B's decoded audit
    # text can tokenize differently when fed back in, especially with Unicode.
    queries = {"query_only": {k: cases[k]["current_request"] for k in ids},
               "fixed_window": {k: fixed[k]["window"]["assembled_query"] for k in ids},
               "query_rewriting": {k: saved[k]["rewrite"]["query"] for k in ids}}
    settings = encoder_settings(cache_dir)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    sys.path.insert(0, str(retrieval_repo))
    from skill_retrieval.api import SkillSearch

    search = SkillSearch.from_paths(candidates=candidates, model_dir=model_dir, revision=TOKENIZER_REVISION,
                                    cache_dir=cache_dir, **settings)
    cells = {}
    with (out / "reference.jsonl").open("x", encoding="utf-8", newline="\n") as stream:
        for method in METHOD_ORDER:
            for strategy in STRATEGIES:
                name = method + "/" + strategy
                cells[name] = compare_cell(search, method, strategy, queries[strategy],
                                           out / name / "runner", stream)
                print(f"[reference {name}] {cells[name]['status']}", flush=True)
    passed = all(cell["status"] == "passed" for cell in cells.values())
    report = {"status": "passed" if passed else "failed", "compared_cells": len(cells), "cells": cells,
              "evidence": ["reference.jsonl", "reference-parity.json"]}
    for key in ("compared_cases", "compared_positions", "mismatch_count"):
        report[key] = sum(cell[key] for cell in cells.values())
    if not passed:
        report["reason"] = "direct B replay differs from C; see cell differences"
    write_json(out / "reference-parity.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("output-dir", "cases", "rewrite-run", "retrieval-repo", "model-dir", "candidates", "cache-dir"):
        parser.add_argument("--" + name, required=True, type=lambda p: Path(p).expanduser().resolve())
    args = parser.parse_args(argv)
    if any((args.output_dir / filename).exists() for filename in ("reference.jsonl", "reference-parity.json")):
        print("Reference evidence already exists. Choose a fresh output directory.", file=sys.stderr)
        return 1
    try:
        report = verify_reference(args.output_dir, args.cases, args.rewrite_run, args.retrieval_repo,
                                  args.model_dir, args.candidates, args.cache_dir)
    except (OSError, ValueError, KeyError, RuntimeError) as error:
        report = {"status": "failed", "reason": str(error)}
        write_json(args.output_dir / "reference-parity.json", report)
    if report["status"] != "passed":
        print(report["reason"], file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
