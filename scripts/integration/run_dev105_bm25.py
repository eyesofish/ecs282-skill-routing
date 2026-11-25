"""Compare three BM25 input strategies on A's provisional 15-by-7 dev cohort."""
import argparse
from functools import partial
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.integration.dev15_inputs import CASES, preflight, reserve_workspace
from scripts.integration.dev15_parity import _ranking_problem, compare_files
from scripts.integration.dev15_stages import (
    RUNNER_FILES, _execute, _records, _require_fields, _validate_runner, score_predictions,
)
from scripts.integration.run_deepseek_smoke import SOURCE, SOURCE_SHA256, write_rows
from scripts.integration.run_dev15_bm25 import environment_versions, run_stage, write_json

STRATEGIES = ("query_only", "fixed_window", "query_rewriting")
CONDITIONS = ("no-history", "related-500", "related-2000", "related-4000",
              "unrelated-500", "unrelated-2000", "unrelated-4000")
REWRITE_SETTINGS = {"provider": "deepseek", "prompt_version": "standalone-en-v1",
                    "thinking": "disabled", "temperature": 0, "max_tokens": 128}


def load_matrix(cases_path, no_history_path):
    with cases_path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != SOURCE_SHA256:
            raise ValueError("provisional dev cohort differs from the pinned v3.3 SHA-256")
    originals = {row["task_id"]: row["current_request"] for row in _records(no_history_path)}
    expected = {(task, condition) for task in originals for condition in CONDITIONS}
    ordered_ids = []
    for row in _records(cases_path):
        task, condition = pair = (row["task_id"], row["condition_id"])
        if pair not in expected:
            raise ValueError(f"unexpected or duplicate dev condition {pair!r}")
        expected.remove(pair)
        _require_fields(row, {"case_id": f"{task}__{condition}__v1", "split": "dev",
                              "schema_version": "1.0", "current_request": originals[task]}, str(pair))
        if not isinstance(row["history"], list) or bool(row["history"]) != (condition != "no-history"):
            raise ValueError(f"{row['case_id']}: history does not match condition")
        ordered_ids.append(row["case_id"])
    if len(originals) != 15 or expected:
        raise ValueError(f"expected all 15 dev tasks and all seven conditions; missing {sorted(expected)}")
    return ordered_ids


def run_or_copy(args, binary, strategy, run_id, cases_path, out, key):
    dest = out / "runner"
    if strategy == "query_rewriting" and args.rewrite_run:
        dest.mkdir()
        for filename in RUNNER_FILES:
            name = Path(filename).name
            shutil.copyfile(args.rewrite_run / name, dest / name)
        return {"status": "passed", "source": "saved_run", "api_calls_this_command": 0}
    command = [str(binary), "--input", str(cases_path), "--output-dir", str(dest),
               "--run-id", run_id, "--strategy", strategy, "--retriever", "bm25", "--top-k", "20",
               "--python", sys.executable, "--retrieval-repo", str(args.retrieval_repo),
               "--model-dir", str(args.model_dir), "--candidates", str(args.candidates),
               "--retrieval-timeout", "5m"]
    if strategy == "query_rewriting":
        command += ["--rewrite-model", args.rewrite_model]
    _execute(command, ROOT, api_key=key if strategy == "query_rewriting" else None)
    return {"status": "passed", "source": "runner"}


def check_rewrite(audit, settings, case_id):
    _require_fields(audit, {**settings, "http_status": 200}, case_id)
    for field in ("returned_model", "requested_at", "query"):
        if not isinstance(audit.get(field), str) or not audit[field].strip():
            raise ValueError(f"{case_id}: missing rewrite.{field}")
    counts = audit.get("usage")
    count_fields = ("prompt_tokens", "completion_tokens", "total_tokens")
    if (not isinstance(counts, dict)
            or any(type(counts.get(k)) is not int or counts[k] < 0 for k in count_fields)):
        raise ValueError(f"{case_id}: invalid rewrite token counts")
    if counts["prompt_tokens"] + counts["completion_tokens"] != counts["total_tokens"]:
        raise ValueError(f"{case_id}: inconsistent rewrite token counts")
    latency = audit.get("latency_ms")
    if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
        raise ValueError(f"{case_id}: invalid rewrite latency")
    return audit["query"]


def verify_evidence(args, out, strategy, run_id, cases_path, case_ids, pool, identity):
    reused = strategy == "query_rewriting" and args.rewrite_run is not None
    _validate_runner(out, cases_path, run_id, args.retrieval_repo, args.model_dir, args.candidates,
                     identity, strategy=strategy, expected_count=len(case_ids), verify_paths=not reused)
    for row in _records(out / RUNNER_FILES[0]):
        problem = _ranking_problem(row, pool, "runner", run_id, strategy)
        if problem:
            raise ValueError(f"{row['case_id']}: {problem}")

    settings = {**REWRITE_SETTINGS, "requested_model": args.rewrite_model}
    if strategy == "query_rewriting":
        config = json.loads((out / RUNNER_FILES[2]).read_text(encoding="utf-8"))
        _require_fields(config.get("rewrite"), settings, "run_config.rewrite")
    rewrites = {}
    for row in _records(out / RUNNER_FILES[1]):
        case_id = row["case_id"]
        before, after = row.get("query_tokens_before"), row.get("query_tokens_after")
        if not isinstance(row.get("effective_query"), str) or not row["effective_query"].strip():
            raise ValueError(f"{case_id}: missing effective BM25 query")
        if (type(before) is not int or type(after) is not int or before < 1
                or after != min(before, 256) or row.get("truncated") is not (before > after)):
            raise ValueError(f"{case_id}: inconsistent BM25 token budget")
        if strategy == "query_rewriting":
            rewrites[case_id] = check_rewrite(row.get("rewrite"), settings, case_id)
    if rewrites:
        write_rows(out / "rewrites.jsonl", ({"case_id": k, "current_request": rewrites[k]} for k in case_ids))
    return {"status": "passed", "cases": len(case_ids), "top_k": 20}


def verify_saved_queries(args, out, case_ids, pool, run_id):
    _execute([sys.executable, str(ROOT / "scripts/integration/reference_bm25.py"),
              "--retrieval-repo", str(args.retrieval_repo), "--model-dir", str(args.model_dir),
              "--candidates", str(args.candidates), "--cases", str(out / "rewrites.jsonl"),
              "--output", str(out / "reference.jsonl")], ROOT)
    report = compare_files(case_ids, pool, out / RUNNER_FILES[0], out / "reference.jsonl",
                           run_id, strategy="query_rewriting", expected_count=len(case_ids))
    write_json(out / "replay-parity.json", report)
    if report["status"] != "passed":
        raise ValueError("saved rewrites do not reproduce the rankings; see replay-parity.json")
    return {"status": "passed", "compared_positions": report["compared_positions"]}


def compare(out, cases_path):
    from scripts.integration.dev105_comparison import write_comparison
    write_comparison(out, cases_path)
    return {"status": "passed"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retrieval-repo", "model-dir", "candidates", "output-dir"):
        parser.add_argument("--" + name, required=True, type=lambda p: Path(p).expanduser().resolve())
    parser.add_argument("--rewrite-run", type=lambda p: Path(p).expanduser().resolve(),
                        help="reuse a completed 105-case query_rewriting runner directory offline")
    parser.add_argument("--rewrite-model", default="deepseek-flash")
    args = parser.parse_args(argv)
    out = args.output_dir
    try:
        reserve_workspace(out)
    except OSError as error:
        print(f"Cannot reserve output directory {out}: {error}", file=sys.stderr)
        return 1
    cases_path = ROOT / SOURCE
    stages = {}
    summary = {"cohort": SOURCE.as_posix(), "scope": "provisional_dev",
               "environment": environment_versions(), "stages": stages}
    try:
        key = None if args.rewrite_run else os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if args.rewrite_run is None and not key:
            raise ValueError("set DEEPSEEK_API_KEY or supply a completed --rewrite-run")
        if not args.rewrite_model.strip():
            raise ValueError("--rewrite-model must be nonempty")
        _, pool, identity = preflight(ROOT, args.retrieval_repo, args.model_dir, args.candidates)
        case_ids = load_matrix(cases_path, ROOT / CASES)
        identity = {**identity, "no_history_cases_sha256": identity["cases_sha256"], "cases_sha256": SOURCE_SHA256}
        summary["inputs"] = identity
        reused_id = None
        if args.rewrite_run is not None:
            config = json.loads((args.rewrite_run / "run_config.json").read_text(encoding="utf-8"))
            reused_id = config["run_id"]
            if not isinstance(reused_id, str) or not reused_id.strip():
                raise ValueError("saved run must have a nonempty run ID")
        stages["preflight"] = {"status": "passed", "cases": len(case_ids)}
        with tempfile.TemporaryDirectory(prefix="dev105-build-") as directory:
            binary = Path(directory) / ("runner.exe" if os.name == "nt" else "runner")
            _execute(["go", "build", "-o", str(binary), "./cmd/runner"], ROOT)
            stages["build"] = {"status": "passed"}
            batch_id = uuid.uuid4().hex
            for strategy in STRATEGIES:
                if strategy == "query_rewriting" and args.rewrite_run is None:
                    failed = [name for name, stage in stages.items() if stage["status"] != "passed"]
                    if failed:
                        reason = "fresh API run skipped after failed checks: " + ", ".join(failed)
                        for step in ("runner", "validation", "scoring", "replay"):
                            stages[f"{strategy}/{step}"] = {"status": "not_run", "reason": reason}
                        continue
                run_id = reused_id if strategy == "query_rewriting" and reused_id else f"dev105-{strategy}-{batch_id}"
                run_dir = out / strategy
                run_dir.mkdir()
                stages[f"{strategy}/runner"] = run_stage(f"{strategy}/runner", run_or_copy, args, binary,
                                                         strategy, run_id, cases_path, run_dir, key)
                stages[f"{strategy}/validation"] = run_stage(
                    f"{strategy}/validation", verify_evidence, args, run_dir, strategy, run_id,
                    cases_path, case_ids, pool, identity)
                scorer = partial(score_predictions, ROOT, run_dir, run_id, args.candidates, cases=cases_path,
                                 strategy=strategy, expected_count=len(case_ids))
                stages[f"{strategy}/scoring"] = run_stage(f"{strategy}/scoring", scorer)
                if strategy == "query_rewriting":
                    if stages[f"{strategy}/validation"]["status"] == "passed":
                        stages["query_rewriting/replay"] = run_stage("query_rewriting/replay", verify_saved_queries,
                                                                      args, run_dir, case_ids, pool, run_id)
                    else:
                        stages["query_rewriting/replay"] = {"status": "not_run", "reason": "invalid rewrite evidence"}
                write_json(out / "result.json", {**summary, "overall": "running"})
        if all(stage["status"] == "passed" for stage in stages.values()):
            stages["comparison"] = run_stage("comparison", compare, out, cases_path)
        else:
            stages["comparison"] = {"status": "not_run", "reason": "strategy checks did not all pass"}
    except (OSError, ValueError, KeyError) as error:
        name = "preflight" if "preflight" not in stages else "execution"
        stages[name] = {"status": "failed", "reason": str(error)}
    summary["overall"] = "passed" if all(s["status"] == "passed" for s in stages.values()) else "failed"
    write_json(out / "result.json", summary)
    for name, stage in stages.items():
        if stage["status"] == "failed":
            print(f"[{name}] {stage['reason']}", file=sys.stderr)
    print(f"{summary['overall']}: {out / 'result.json'}", flush=True)
    return int(summary["overall"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
