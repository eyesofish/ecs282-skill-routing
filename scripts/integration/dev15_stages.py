"""Build and invoke C and evaluate its published predictions with A."""

import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from src.evaluation.metrics import METRIC_NAMES
from scripts.integration.dev15_inputs import CASES, GOLD, offline_env


RUNNER_FILES = ("runner/predictions.jsonl", "runner/query-audit.jsonl", "runner/run_config.json")


def _execute(args, root, *, api_key=None):
    env = {**offline_env(), "PYTHONIOENCODING": "utf-8"}
    if api_key is not None:
        env["DEEPSEEK_API_KEY"] = api_key
    result = subprocess.run(args, cwd=root, capture_output=True, encoding="utf-8", errors="replace",
                            env=env)
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        if api_key:
            detail = detail.replace(api_key, "[redacted]")
        command = "go build" if args[0] == "go" else Path(args[0]).name
        raise ValueError(f"{command} exited with code {result.returncode}: {detail[-2000:]}")


def _require_fields(record, expected, source):
    if not isinstance(record, dict):
        raise ValueError(f"{source}: expected an object")
    for key, value in expected.items():
        actual = record.get(key)
        if type(actual) is not type(value) or actual != value:
            raise ValueError(f"{source}.{key}: expected {value!r}, got {actual!r}")


def _records(path):
    with path.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream, 1):
            try:
                row = json.loads(line)
            except ValueError as error:
                raise ValueError(f"{path.name}:{index}: {error}") from error
            if not isinstance(row, dict) or not isinstance(row.get("case_id"), str):
                raise ValueError(f"{path.name}:{index}: missing case_id")
            yield row


def _validate_runner(output_dir, cases, run_id, retrieval_repo, model_dir, candidates, identity,
                     *, strategy="query_only", method="bm25", expected_count=15, verify_paths=True):
    predictions, audit, config_path = [output_dir / filename for filename in RUNNER_FILES]
    config = json.loads(config_path.read_text(encoding="utf-8"))
    _require_fields(config, {
        "schema_version": 1, "run_id": run_id, "strategy": strategy, "method": method,
        "top_k": 20, "simulated": False, "input_sha256": identity["cases_sha256"],
        "status": "completed", "total": expected_count,
        "succeeded": expected_count, "failed": 0,
    }, config_path.name)
    backend_key = "bm25" if method == "bm25" else "retrieval"
    _require_fields(config.get(backend_key), {
        "candidates_sha256": identity["candidate_sha256"], "retrieval_code_dirty": False,
        "retrieval_revision": identity["retrieval_commit"], "tokenizer_files_sha256": identity["tokenizer_sha256"],
    }, f"run_config.json.{backend_key}")
    if verify_paths:
        _require_fields(config, {"input_file": str(cases)}, config_path.name)
        _require_fields(config[backend_key], {
            "python": sys.executable, "retrieval_repo": str(retrieval_repo),
            "candidates": str(candidates), "model_dir": str(model_dir),
        }, f"run_config.json.{backend_key}")

    expected_ids = {case["case_id"] for case in _records(cases)}
    for path, required in (
        (predictions, {"status": "success", "schema_version": "1.0", "run_id": run_id,
                       "method": method, "strategy": strategy}),
        (audit, {"status": "success", "pool_size": identity["candidate_count"]}),
    ):
        remaining = expected_ids.copy()
        for row in _records(path):
            case_id = row["case_id"]
            if case_id not in remaining:
                raise ValueError(f"{path.name}: unexpected or duplicate case {case_id!r}")
            remaining.remove(case_id)
            _require_fields(row, required, f"{path.name}[{case_id}]")
        if remaining:
            raise ValueError(f"{path.name}: missing {sorted(remaining)}")


def run_runner(root, output_dir, run_id, retrieval_repo, model_dir, candidates, identity):
    """Build C in a temporary directory and check its published evidence."""
    cases = root / CASES
    try:
        with tempfile.TemporaryDirectory(prefix="dev15-build-") as directory:
            binary = Path(directory) / ("runner.exe" if os.name == "nt" else "runner")
            _execute(["go", "build", "-o", str(binary), "./cmd/runner"], root)
            _execute([
                str(binary), "--input", str(cases), "--output-dir", str(output_dir / "runner"),
                "--run-id", run_id, "--retriever", "bm25", "--strategy", "query_only", "--top-k", "20",
                "--retrieval-repo", str(retrieval_repo), "--python", sys.executable,
                "--candidates", str(candidates), "--model-dir", str(model_dir), "--retrieval-timeout", "5m",
            ], root)
        _validate_runner(output_dir, cases, run_id, retrieval_repo, model_dir, candidates, identity)
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error),
                "evidence": [name for name in RUNNER_FILES if (output_dir / name).is_file()]}
    return {"status": "passed", "evidence": list(RUNNER_FILES)}


def score_predictions(root, output_dir, run_id, candidates, *, cases=None, strategy="query_only",
                      method="bm25", expected_count=15):
    """Run the pinned evaluator and retain its unmodified report, even on failure."""
    report_path = output_dir / "evaluation.json"
    try:
        _execute([
            sys.executable, "-m", "src.evaluation.evaluate_predictions",
            "--cases", str(cases or root / CASES), "--gold", str(root / GOLD),
            "--predictions", str(output_dir / RUNNER_FILES[0]), "--candidates", str(candidates),
            "--incomplete-policy", "error", "--output", str(report_path),
        ], root)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        _require_fields(report, {"schema_version": "1.0", "complete": True, "incomplete_policy": "error",
                                 "validation_errors": []}, "evaluation.json")
        _require_fields(report.get("run"), {"run_id": run_id, "strategy": strategy, "method": method},
                        "evaluation.run")
        _require_fields(report.get("counts"), {"expected": expected_count, "predictions_received": expected_count,
                        "success": expected_count,
                        "error": 0, "missing": 0, "invalid": 0, "unexpected": 0}, "evaluation.counts")
        aggregate = report.get("aggregate")
        for metric in METRIC_NAMES:
            value = aggregate.get(metric) if isinstance(aggregate, dict) else None
            if type(value) not in (float, int) or not math.isfinite(value):
                raise ValueError(f"evaluation.aggregate.{metric}: expected a finite number, got {value!r}")
    except (OSError, ValueError) as error:
        return {"status": "failed", "reason": str(error),
                "evidence": [report_path.name] if report_path.is_file() else []}
    return {"status": "passed", "evidence": [report_path.name]}
