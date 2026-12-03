"""Run and strictly score the offline 3-strategy × 3-retriever dev experiment."""

import argparse
import csv
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.integration.dev105_cache import verify_weights
from scripts.integration.dev105_comparison import check_window, index_rows
from scripts.integration.dev15_inputs import CASES, preflight, reserve_workspace
from scripts.integration.dev15_parity import _ranking_problem
from scripts.integration.dev15_stages import _execute, _records, _require_fields, _validate_runner, score_predictions
from scripts.integration.run_deepseek_smoke import SOURCE, SOURCE_SHA256
from scripts.integration.run_dev15_bm25 import environment_versions, run_stage, write_json
from scripts.integration.run_dev105_bm25 import load_matrix
from src.analysis.analyze_runs import METHOD_ORDER, STRATEGY_ORDER, load_cases, load_report
from src.evaluation.metrics import METRIC_NAMES

REWRITE_DIR = ROOT / "specs/005-fixed-window-bm25/dev-replay"
REPLAY_ID = {
    "source_run_id": "dev105-deepseek-v33-005",
    "source_config_sha256": "9a3b2660f51e1ccb4fccc4509681a4ad0a952dec844fac39f13737ba04fa08f4",
    "source_audit_sha256": "11ad1d980dfa48030290a6572f0ef87b07a1298e353bc9d299280bd8b0f5e2ea",
}


def inputs(args, cases):
    _, pool, identity = preflight(ROOT, args.retrieval_repo, args.model_dir, args.candidates)
    case_ids = load_matrix(cases, ROOT / CASES)
    weights_sha = verify_weights(args.model_dir)
    for name, field in (("run_config.json", "source_config_sha256"), ("query-audit.jsonl", "source_audit_sha256")):
        raw = (args.rewrite_run / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != REPLAY_ID[field]:
            raise ValueError(f"{args.rewrite_run / name}: SHA-256 differs from the frozen #12 rewrite run")
    identity.update(dense_cache_identity(args.cache_dir, len(pool), identity["tokenizer_revision"]))
    identity.update(no_history_cases_sha256=identity["cases_sha256"], cases_sha256=SOURCE_SHA256,
                    model_weights_sha256=weights_sha, rewrite_source=REPLAY_ID)
    return case_ids, pool, identity


def dense_cache_identity(cache_dir, count, revision):
    manifest_data = (cache_dir / "manifest.json").read_bytes()
    manifest = json.loads(manifest_data.decode("utf-8"))
    _require_fields(manifest, {"schema": 2, "rows": count, "dimension": 768, "dtype": "<f4"}, "cache manifest")
    _require_fields(manifest["encoder"], {"model": "intfloat/multilingual-e5-base",
                    "revision": revision}, "cache encoder")
    return {"cache_manifest_sha256": hashlib.sha256(manifest_data).hexdigest(),
            "matrix_sha256": manifest["matrix_sha256"], "encoder": manifest["encoder"]}


def cell_command(args, binary, cases, folder, run_id, method, strategy):
    cmd = [str(binary), "--input", str(cases), "--output-dir", str(folder / "runner"),
           "--run-id", run_id, "--retriever", method, "--strategy", strategy, "--top-k", "20",
           "--python", sys.executable, "--retrieval-repo", str(args.retrieval_repo),
           "--model-dir", str(args.model_dir), "--candidates", str(args.candidates), "--retrieval-timeout", "5m"]
    if method != "bm25":
        cmd.extend(["--cache-dir", str(args.cache_dir)])
    return cmd


def run_cell(args, binary, cases, folder, run_id, method, strategy):
    cmd = cell_command(args, binary, cases, folder, run_id, method, strategy)
    if strategy == "query_rewriting":
        cmd.extend(["--rewrite-run", str(args.rewrite_run)])
    _execute(cmd, ROOT)
    return {"status": "passed", "run_id": run_id}


def validate_cell(args, cases, folder, run_id, method, strategy, case_ids, pool, identity, *, replay_id=REPLAY_ID):
    _validate_runner(folder, cases, run_id, args.retrieval_repo, args.model_dir, args.candidates,
                     identity, method=method, strategy=strategy, expected_count=len(case_ids))
    config = json.loads((folder / "runner/run_config.json").read_text(encoding="utf-8"))
    if method != "bm25":
        encoder = identity["encoder"]
        _require_fields(config["retrieval"], {"cache_dir": str(args.cache_dir),
                        "cache_manifest_sha256": identity["cache_manifest_sha256"], "device": encoder["device"],
                        "num_threads": encoder["torch_num_threads"], "batch_size": encoder["batch_size"]},
                        "run_config.retrieval")
    if strategy == "query_rewriting" and replay_id is not None:
        _require_fields(config.get("rewrite_replay"), {**replay_id, "api_calls": 0}, "run_config.rewrite_replay")
    for row in _records(folder / "runner/predictions.jsonl"):
        problem = _ranking_problem(row, pool, "runner", run_id, strategy, method)
        if problem:
            raise ValueError(f"{row['case_id']}: {problem}")
    return {"status": "passed", "cases": len(case_ids), "ranked_positions": 20 * len(case_ids)}


def direct_reference(args, cases, case_ids):
    _execute([sys.executable, str(ROOT / "scripts/integration/dev105_reference.py"),
              "--output-dir", str(args.output_dir), "--cases", str(cases), "--rewrite-run", str(args.rewrite_run),
              "--retrieval-repo", str(args.retrieval_repo), "--model-dir", str(args.model_dir),
              "--candidates", str(args.candidates), "--cache-dir", str(args.cache_dir)], ROOT)
    report = json.loads((args.output_dir / "reference-parity.json").read_text(encoding="utf-8"))
    cells = len(METHOD_ORDER) * len(STRATEGY_ORDER)
    positions = cells * len(case_ids) * 20
    _require_fields(report, {"status": "passed", "compared_cells": cells, "compared_cases": cells * len(case_ids),
                    "compared_positions": positions, "mismatch_count": 0}, "direct-B parity")
    if set(report["cells"]) != {f"{m}/{s}" for m, s in product(METHOD_ORDER, STRATEGY_ORDER)}:
        raise ValueError("direct-B parity does not cover all method/strategy combinations")
    return {"status": "passed", "compared_positions": positions, "evidence": ["reference-parity.json"]}


def paired_results(out, cases_path):
    labels = load_cases(cases_path)
    originals = index_rows(cases_path, labels)
    rows = {key: {"case_id": key, **value} for key, value in labels.items()}
    for method in METHOD_ORDER:
        ranks, audits = {}, {}
        for strategy in STRATEGY_ORDER:
            folder = out / method / strategy
            report = load_report(folder / "evaluation.json", labels, allow_incomplete=False)
            _require_fields(report, {"method": method, "strategy": strategy}, str(folder))
            ranks[strategy] = index_rows(folder / "runner/predictions.jsonl", labels)
            audits[strategy] = index_rows(folder / "runner/query-audit.jsonl", labels)
            prefix = f"{method}_{strategy}_"
            for key, row in rows.items():
                metrics = report["cases"][key]["metrics"]
                for name in METRIC_NAMES:
                    row[prefix + name] = metrics[name]
                row[prefix + "top1"] = ranks[strategy][key]["ranked_skill_ids"][0]
        for key, case in originals.items():
            equal = ranks["query_only"][key]["ranked_skill_ids"] == ranks["fixed_window"][key]["ranked_skill_ids"]
            check_window(case, audits["query_only"][key], audits["fixed_window"][key], equal)
    with (out / "paired.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(next(iter(rows.values()))))
        writer.writeheader()
        writer.writerows(rows.values())
    return {"status": "passed", "cases": len(rows), "evidence": ["paired.csv"]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    def path_arg(value):
        return Path(value).expanduser().resolve()
    for option in ("retrieval-repo", "model-dir", "candidates", "cache-dir", "output-dir"):
        parser.add_argument("--" + option, required=True, type=path_arg)
    parser.add_argument("--rewrite-run", type=path_arg, default=REWRITE_DIR,
                        help="directory containing the frozen #12 rewrite audit and run config")
    args = parser.parse_args(argv)
    out = args.output_dir
    try:
        reserve_workspace(out)
    except OSError as error:
        print(f"Cannot reserve output directory {out}: {error}", file=sys.stderr)
        return 1

    cases = ROOT / SOURCE
    stages = {}
    summary = {"scope": "provisional_dev", "cohort": SOURCE.as_posix(), "api_calls_this_command": 0,
               "environment": environment_versions(), "stages": stages}
    try:
        case_ids, pool, identity = inputs(args, cases)
        summary["inputs"] = identity
        stages["preflight"] = {"status": "passed", "cases": len(case_ids)}
        with tempfile.TemporaryDirectory(prefix="dev105-matrix-") as tmp:
            binary = Path(tmp) / ("runner.exe" if os.name == "nt" else "runner")
            _execute(["go", "build", "-o", str(binary), "./cmd/runner"], ROOT)
            stages["build"] = {"status": "passed"}
            batch = uuid.uuid4().hex
            for method, strategy in product(METHOD_ORDER, STRATEGY_ORDER):
                name = f"{method}/{strategy}"
                folder = out / name
                folder.mkdir(parents=True)
                run_id = f"dev105-{method}-{strategy}-{batch}"
                stages[name + "/runner"] = run_stage(name + "/runner", run_cell, args, binary, cases, folder,
                                                     run_id, method, strategy)
                stages[name + "/validation"] = run_stage(name + "/validation", validate_cell, args, cases, folder,
                                                         run_id, method, strategy, case_ids, pool, identity)
                stages[name + "/scoring"] = score_predictions(ROOT, folder, run_id, args.candidates, cases=cases,
                                    method=method, strategy=strategy, expected_count=len(case_ids))
                write_json(out / "result.json", {**summary, "overall": "running"})
        if all(s["status"] == "passed" for s in stages.values()):
            stages["reference"] = run_stage("reference", direct_reference, args, cases, case_ids)
            stages["pairing"] = run_stage("pairing", paired_results, out, cases)
        else:
            stages["reference"] = {"status": "not_run", "reason": "one or more method/strategy runs failed"}
            stages["pairing"] = {"status": "not_run", "reason": "one or more method/strategy runs failed"}
    except (OSError, ValueError, KeyError) as error:
        name = "execution" if "preflight" in stages else "preflight"
        stages[name] = {"status": "failed", "reason": str(error)}
    summary["overall"] = "passed" if all(s["status"] == "passed" for s in stages.values()) else "failed"
    write_json(out / "result.json", summary)
    for name, result in stages.items():
        if result["status"] == "failed":
            print(f"[{name}] {result['reason']}", file=sys.stderr)
    print(f"{summary['overall']}: {out / 'result.json'}", flush=True)
    return int(summary["overall"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
