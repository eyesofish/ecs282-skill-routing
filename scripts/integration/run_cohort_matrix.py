"""Produce nine prediction files for one development, main or diagnostic cohort."""

import argparse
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

from scripts.integration.cohort_cases import load_cohort
from scripts.integration.dev105_cache import verify_weights
from scripts.integration.dev15_inputs import _git, reserve_workspace, retrieval_inputs
from scripts.integration.dev15_stages import _execute, _records, _require_fields
from scripts.integration.run_dev15_bm25 import environment_versions, write_json
from scripts.integration.run_dev105_bm25 import REWRITE_SETTINGS, check_rewrite
from scripts.integration.run_dev105_matrix import cell_command, dense_cache_identity, validate_cell
from src.analysis.analyze_runs import METHOD_ORDER, STRATEGY_ORDER


def asset_inputs(args):
    revision = _git(args.retrieval_repo, "rev-parse", "HEAD")
    pool, identity = retrieval_inputs(ROOT, args.retrieval_repo, args.model_dir, args.candidates, revision)
    identity["model_weights_sha256"] = verify_weights(args.model_dir)
    identity.update(dense_cache_identity(args.cache_dir, len(pool), identity["tokenizer_revision"]))
    return pool, identity


def source_evidence(run_dir, cases_sha, case_ids, rewrite_model):
    """Bind every replay to successful original API responses for these case bytes."""
    config_raw = (run_dir / "run_config.json").read_bytes()
    config = json.loads(config_raw)
    count = len(case_ids)
    _require_fields(config, {"input_sha256": cases_sha, "schema_version": 1, "simulated": False,
                             "strategy": "query_rewriting", "status": "completed", "total": count,
                             "succeeded": count, "failed": 0}, "rewrite source")
    settings = {**REWRITE_SETTINGS, "requested_model": rewrite_model}
    _require_fields(config.get("rewrite"), settings, "rewrite source settings")
    run_id = config.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip() or config.get("rewrite_replay") is not None:
        raise ValueError("rewrite source must be an original live run with a nonempty run ID")

    audit_raw = (run_dir / "query-audit.jsonl").read_bytes()
    remaining = set(case_ids)
    queries = {}
    for line in audit_raw.splitlines():
        row = json.loads(line)
        key = row["case_id"]
        if key not in remaining:
            raise ValueError(f"unexpected or duplicate rewrite for {key!r}")
        remaining.remove(key)
        _require_fields(row, {"status": "success"}, key)
        rewrite = row.get("rewrite")
        queries[key] = check_rewrite(rewrite, settings, key)
        if rewrite.get("source_run_id"):
            raise ValueError(f"{key}: expected an original live rewrite")
    if remaining:
        raise ValueError(f"missing original rewrites for {sorted(remaining)}")
    replay_id = {"source_run_id": run_id,
                 "source_config_sha256": hashlib.sha256(config_raw).hexdigest(),
                 "source_audit_sha256": hashlib.sha256(audit_raw).hexdigest()}
    return replay_id, queries


def verify_rewrites(folder, queries):
    # validate_cell checks the audit ID set and uniqueness before this comparison.
    for row in _records(folder / "runner/query-audit.jsonl"):
        key = row["case_id"]
        rewrite = row.get("rewrite")
        if not isinstance(rewrite, dict) or rewrite.get("query") != queries[key]:
            raise ValueError(f"{folder}: rewrite differs from the saved response for {key}")


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cohort", choices=("main", "diagnostic", "dev"), required=True)
    def path(value):
        return Path(value).expanduser().resolve()
    for name in ("cases", "retrieval-repo", "model-dir", "candidates", "cache-dir", "output-dir"):
        parser.add_argument("--" + name, required=True, type=path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--rewrite-run", type=path, help="replay a completed live run for the exact input file")
    mode.add_argument("--live-rewrites", action="store_true", help="call DeepSeek once per case")
    parser.add_argument("--rewrite-model", default="deepseek-flash")
    args = parser.parse_args(argv)
    if not args.rewrite_model.strip():
        parser.error("--rewrite-model must be nonempty")
    return args


def main(argv=None):
    args = parse_args(argv)
    out = args.output_dir
    try:
        reserve_workspace(out)
    except OSError as error:
        print(f"Cannot create a new output directory: {error}", file=sys.stderr)
        return 1

    cells = {}
    result = {"overall": "running", "cohort": args.cohort, "cases": str(args.cases),
              "rewrite_mode": "live" if args.live_rewrites else "replay", "cells": cells,
              "api_calls_this_command": 0, "environment": environment_versions()}
    stage = "preflight"
    try:
        cases_sha = hashlib.sha256(args.cases.read_bytes()).hexdigest()
        case_ids = load_cohort(args.cases, args.cohort)
        source = args.rewrite_run
        replay_id, queries = None, None
        if source is not None:
            replay_id, queries = source_evidence(source, cases_sha, case_ids, args.rewrite_model)
            result["rewrite_source"] = {"directory": str(source), **replay_id}
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip() if args.live_rewrites else None
        if args.live_rewrites and not key:
            raise ValueError("--live-rewrites requires DEEPSEEK_API_KEY")
        pool, identity = asset_inputs(args)
        identity["cases_sha256"] = cases_sha
        result.update(case_count=len(case_ids), inputs=identity)

        stage = "build"
        batch = uuid.uuid4().hex
        with tempfile.TemporaryDirectory(prefix="cohort-matrix-") as temp:
            binary = Path(temp) / ("runner.exe" if os.name == "nt" else "runner")
            _execute(["go", "build", "-o", str(binary), "./cmd/runner"], ROOT)
            # The six local cells validate every backend before the first paid call.
            for strategy, method in product(STRATEGY_ORDER, METHOD_ORDER):
                stage = f"{method}/{strategy}"
                print(f"[{stage}] running", flush=True)
                folder = out / stage
                folder.mkdir(parents=True)
                run_id = f"{args.cohort}-{method}-{strategy}-{batch}"
                cell = {"status": "running", "run_id": run_id}
                cells[stage] = cell
                cmd = cell_command(args, binary, args.cases, folder, run_id, method, strategy)
                live = strategy == "query_rewriting" and source is None
                if strategy == "query_rewriting":
                    cmd.extend(["--rewrite-model", args.rewrite_model])
                    if live:
                        # An interrupted live run may have issued unrecorded requests.
                        result["api_calls_this_command"] = None
                    else:
                        cmd.extend(["--rewrite-run", str(source)])
                write_json(out / "result.json", result)
                _execute(cmd, ROOT, api_key=key if live else None)
                validate_cell(args, args.cases, folder, run_id, method, strategy, case_ids, pool,
                              identity, replay_id=replay_id)
                if live:
                    source = folder / "runner"
                    replay_id, queries = source_evidence(source, cases_sha, case_ids, args.rewrite_model)
                    result["rewrite_source"] = {"directory": str(source), **replay_id}
                    result["api_calls_this_command"] = len(case_ids)
                if strategy == "query_rewriting":
                    verify_rewrites(folder, queries)
                cell.update(status="passed", predictions=f"{stage}/runner/predictions.jsonl",
                            audit=f"{stage}/runner/query-audit.jsonl", config=f"{stage}/runner/run_config.json")
        result["overall"] = "passed"
    except (OSError, ValueError, TypeError, KeyError) as error:
        if stage in cells:
            cells[stage]["status"] = "failed"
        result.update(overall="failed", failed_stage=stage, reason=str(error))
        print(f"[{stage}] {error}", file=sys.stderr)
    write_json(out / "result.json", result)
    print(f"{result['overall']}: {out / 'result.json'}", flush=True)
    return int(result["overall"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
