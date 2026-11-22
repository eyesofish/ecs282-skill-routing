#!/usr/bin/env python3
"""Run and verify the fixed 15-case Query Only BM25 baseline."""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import tempfile
import uuid
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.integration.dev15_inputs import CASES, offline_env, parse_args, preflight, reserve_workspace
from scripts.integration.dev15_parity import compare_files
from scripts.integration.dev15_stages import run_runner, score_predictions

STAGES = ("preflight", "runner", "reference", "parity", "scoring")


def environment_versions():
    versions = {"python": platform.python_version()}
    for package in ("numpy", "torch", "transformers", "tokenizers", "sentencepiece", "jsonschema"):
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = None
    try:
        versions["go"] = subprocess.check_output(["go", "version"], text=True, env=offline_env()).strip()
    except (OSError, subprocess.CalledProcessError):
        versions["go"] = None
    return versions


def write_json(path, value):
    """Replace the target only after a complete UTF-8 document has been written."""
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def run_reference(root, output_dir, retrieval_repo, model_dir, candidates):
    output = output_dir / "reference.jsonl"
    command = [sys.executable, str(root / "scripts/integration/reference_bm25.py"),
               "--retrieval-repo", str(retrieval_repo), "--model-dir", str(model_dir),
               "--candidates", str(candidates), "--cases", str(root / CASES), "--output", str(output)]
    run = subprocess.run(command, cwd=root, capture_output=True, encoding="utf-8", errors="replace",
                         env={**offline_env(), "PYTHONIOENCODING": "utf-8"})
    evidence = [output.name] if output.is_file() else []
    if run.returncode:
        return {"status": "failed", "returncode": run.returncode, "evidence": evidence,
                "reason": run.stderr.strip() or f"Reference process exited with {run.returncode}"}
    if not evidence:
        return {"status": "failed", "reason": "Reference process did not publish reference.jsonl"}
    return {"status": "passed", "returncode": 0, "evidence": evidence}


def compare_rankings(out, case_ids, pool_ids, run_id):
    report = compare_files(case_ids, pool_ids, out / "runner/predictions.jsonl",
                           out / "reference.jsonl", run_id)
    write_json(out / "parity.json", report)
    stage = {"status": report["status"], "evidence": ["parity.json"]}
    if stage["status"] != "passed":
        stage["reason"] = (f"Compared {report['compared_cases']}/{len(case_ids)} cases, "
                           f"{report['mismatch_count']} different positions. See parity.json for details.")
    return stage


def run_stage(name, function, *args):
    print(f"[{name}] running", flush=True)
    try:
        stage = function(*args)
    except Exception as error:
        stage = {"status": "failed", "reason": f"{type(error).__name__}: {error}"}
    print(f"[{name}] {stage['status']}", flush=True)
    return stage


def overall_status(stages):
    return "passed" if all(stages[name]["status"] == "passed" for name in STAGES) else "failed"


def main(argv=None):
    args = parse_args(argv)
    out = args.output_dir
    try:
        reserve_workspace(out)
    except (OSError, ValueError) as error:
        print(f"Cannot create new output directory {out}: {error}", file=sys.stderr)
        return 1

    run_id = f"dev15-bm25-{uuid.uuid4().hex}"
    stages = {name: {"status": "not_run", "reason": "Preflight did not pass"} for name in STAGES}
    result = {"run_id": run_id, "stages": stages, "environment": environment_versions()}
    print(f"[preflight] {run_id}", flush=True)
    try:
        case_ids, pool_ids, identity = preflight(ROOT, args.retrieval_repo, args.model_dir, args.candidates)
    except Exception as error:
        stages["preflight"] = {"status": "failed", "reason": f"{type(error).__name__}: {error}"}
    else:
        result["inputs"] = identity
        stages["preflight"] = {"status": "passed"}
        stages["runner"] = run_stage("runner", run_runner, ROOT, out, run_id, args.retrieval_repo,
                                     args.model_dir, args.candidates, identity)
        stages["reference"] = run_stage("reference", run_reference, ROOT, out, args.retrieval_repo,
                                        args.model_dir, args.candidates)
        predictions = out / "runner/predictions.jsonl"
        if predictions.is_file() and (out / "reference.jsonl").is_file():
            stages["parity"] = run_stage("parity", compare_rankings, out, case_ids, pool_ids, run_id)
        else:
            missing = [p for p in ("runner/predictions.jsonl", "reference.jsonl") if not (out / p).is_file()]
            stages["parity"] = {"status": "not_run", "reason": "Missing " + ", ".join(missing)}
        if predictions.is_file():
            stages["scoring"] = run_stage("scoring", score_predictions, ROOT, out, run_id, args.candidates)
        else:
            stages["scoring"] = {"status": "not_run", "reason": "Missing runner/predictions.jsonl"}

    result["overall"] = overall_status(stages)
    try:
        write_json(out / "result.json", result)
    except (OSError, ValueError, TypeError) as error:
        print(f"Cannot publish result.json: {error}", file=sys.stderr)
        return 1
    print(f"{result['overall']}: {out / 'result.json'}")
    if result["overall"] == "failed":
        for name in STAGES:
            if stages[name]["status"] == "failed":
                print(f"[{name}] {stages[name]['reason']}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
