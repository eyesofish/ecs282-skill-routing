"""Verify two real history-aware rewrites against direct Python BM25 and A's strict scorer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.integration.dev15_inputs import preflight, reserve_workspace
from scripts.integration.dev15_parity import compare_files
from scripts.integration.dev15_stages import _execute, _records, _require_fields, _validate_runner, score_predictions
from scripts.integration.run_dev15_bm25 import run_stage, write_json

SOURCE = Path("data/stage2/provisional/dev15_v3.3_cases.jsonl")
SOURCE_SHA256 = "1348ed1264bef05befcc1ef05897cebece7b1bd0c3bdb9650e194ea8d23b58ac"
TASK_ID = "exoplanet-detection-period"
CONDITIONS = ("related-500", "unrelated-500")
CASE_IDS = tuple(f"{TASK_ID}__{condition}__v1" for condition in CONDITIONS)
STRATEGY = "query_rewriting"


def write_rows(path, rows):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, allow_nan=False), file=stream)


def prepare_cases(root, out):
    data = (root / SOURCE).read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA256:
        raise ValueError("provisional dev cohort SHA-256 differs from the agreed v3.3 source")
    rows = {}
    for line in data.decode("utf-8").splitlines():
        row = json.loads(line)
        case_id = row["case_id"]
        if case_id not in CASE_IDS:
            continue
        if case_id in rows:
            raise ValueError(f"duplicate smoke case: {case_id}")
        _require_fields(row, {"schema_version": "1.0", "task_id": TASK_ID, "split": "dev",
                              "condition_id": CONDITIONS[CASE_IDS.index(case_id)]}, case_id)
        if not row["history"] or not row["current_request"].strip():
            raise ValueError(f"missing history or current request: {case_id}")
        rows[case_id] = {k: row[k] for k in ("schema_version", "case_id", "task_id", "split",
                                             "condition_id", "current_request")}
        rows[case_id]["history"] = [{k: msg[k] for k in ("role", "content")} for msg in row["history"]]
    if set(rows) != set(CASE_IDS):
        raise ValueError("expected exactly the related-500 and unrelated-500 cases")
    if len({r["current_request"] for r in rows.values()}) != 1:
        raise ValueError("paired histories must use the same current request")
    cases = out / "cases.jsonl"
    write_rows(cases, (rows[key] for key in CASE_IDS))
    return cases


def run_cases(args, cases, run_id, identity, key):
    out = args.output_dir
    with tempfile.TemporaryDirectory(prefix="rewrite-smoke-") as temp:
        runner = Path(temp) / ("runner.exe" if os.name == "nt" else "runner")
        _execute(["go", "build", "-o", str(runner), "./cmd/runner"], ROOT)
        _execute([str(runner), "--input", str(cases), "--output-dir", str(out / "runner"),
                  "--run-id", run_id, "--strategy", STRATEGY, "--retriever", "bm25", "--top-k", "20",
                  "--rewrite-model", args.rewrite_model, "--python", sys.executable,
                  "--model-dir", str(args.model_dir), "--candidates", str(args.candidates),
                  "--retrieval-repo", str(args.retrieval_repo), "--retrieval-timeout", "5m"], ROOT, api_key=key)
    _validate_runner(out, cases, run_id, args.retrieval_repo, args.model_dir, args.candidates, identity,
                     strategy=STRATEGY, expected_count=len(CASE_IDS))
    return {"status": "passed"}


def reference_from_audit(args):
    out = args.output_dir
    rewrites = {}
    seen = set()
    for row in _records(out / "runner/query-audit.jsonl"):
        case_id = row["case_id"]
        if case_id not in CASE_IDS or case_id in seen:
            raise ValueError(f"unexpected or duplicate audit: {case_id}")
        seen.add(case_id)
        audit = row.get("rewrite")
        if not audit or not audit.get("query", "").strip():
            if row.get("status") == "error":
                continue
            raise ValueError(f"missing saved rewrite: {case_id}")
        _require_fields(audit, {"provider": "deepseek", "requested_model": args.rewrite_model, "thinking": "disabled",
                                "max_tokens": 128}, case_id)
        for name in ("prompt_version", "returned_model", "requested_at"):
            if not isinstance(audit.get(name), str) or not audit[name].strip():
                raise ValueError(f"{case_id}: missing rewrite.{name}")
        usage = audit["usage"]
        for name in ("prompt_tokens", "completion_tokens", "total_tokens"):
            if type(usage[name]) is not int or usage[name] < 0:
                raise ValueError(f"{case_id}: invalid token usage")
        if usage["total_tokens"] != usage["prompt_tokens"] + usage["completion_tokens"]:
            raise ValueError(f"{case_id}: token counts do not add up")
        if type(audit.get("latency_ms")) not in (int, float) or not audit["latency_ms"] >= 0:
            raise ValueError(f"{case_id}: invalid rewrite latency")
        rewrites[case_id] = audit["query"]
    if not rewrites:
        raise ValueError("no saved rewrites are available for direct BM25")
    queries = out / "rewrites.jsonl"
    write_rows(queries, ({"case_id": key, "current_request": rewrites[key]} for key in CASE_IDS if key in rewrites))
    _execute([sys.executable, str(ROOT / "scripts/integration/reference_bm25.py"),
              "--retrieval-repo", str(args.retrieval_repo), "--model-dir", str(args.model_dir),
              "--candidates", str(args.candidates), "--cases", str(queries),
              "--output", str(out / "reference.jsonl")], ROOT)
    if len(rewrites) != len(CASE_IDS):
        raise ValueError(f"missing rewrites for {sorted(set(CASE_IDS) - rewrites.keys())}")
    return {"status": "passed"}


def compare_rewrites(out, pool, run_id):
    report = compare_files(CASE_IDS, pool, out / "runner/predictions.jsonl", out / "reference.jsonl",
                           run_id, strategy=STRATEGY, expected_count=len(CASE_IDS))
    write_json(out / "parity.json", report)
    if report["status"] != "passed":
        raise ValueError("BM25 rankings differ or coverage is incomplete; see parity.json")
    return {"status": "passed"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retrieval-repo", "model-dir", "candidates", "output-dir"):
        parser.add_argument("--" + name, type=lambda p: Path(p).expanduser().resolve(), required=True)
    parser.add_argument("--rewrite-model", default="deepseek-flash")
    args = parser.parse_args(argv)
    out = args.output_dir
    try:
        reserve_workspace(out)
    except OSError as error:
        print(f"Cannot create fresh output directory: {error}", file=sys.stderr)
        return 1

    run_id = "deepseek-smoke-" + uuid.uuid4().hex
    stages = {name: {"status": "not_run", "reason": "preflight did not pass"}
              for name in ("preflight", "runner", "reference", "parity", "scoring")}
    summary = {"run_id": run_id, "case_ids": CASE_IDS, "history_source": SOURCE.as_posix(),
               "source_sha256": SOURCE_SHA256, "requested_model": args.rewrite_model, "stages": stages}
    try:
        key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not key:
            raise ValueError("set DEEPSEEK_API_KEY in the environment")
        if not args.rewrite_model.strip():
            raise ValueError("rewrite model must be nonempty")
        cases = prepare_cases(ROOT, out)
        _, pool, identity = preflight(ROOT, args.retrieval_repo, args.model_dir, args.candidates)
    except (OSError, ValueError, KeyError) as error:
        stages["preflight"] = {"status": "failed", "reason": str(error)}
    else:
        identity = {**identity, "dev15_cases_sha256": identity["cases_sha256"],
                    "cases_sha256": hashlib.sha256(cases.read_bytes()).hexdigest()}
        summary["inputs"] = identity
        stages["preflight"] = {"status": "passed"}
        stages["runner"] = run_stage("runner", run_cases, args, cases, run_id, identity, key)
        predictions = out / "runner/predictions.jsonl"
        stages["reference"] = (run_stage("reference", reference_from_audit, args)
                               if (out / "runner/query-audit.jsonl").is_file() else
                               {"status": "not_run", "reason": "missing query-audit.jsonl"})
        stages["parity"] = (run_stage("parity", compare_rewrites, out, pool, run_id)
                            if predictions.is_file() and (out / "reference.jsonl").is_file() else
                            {"status": "not_run", "reason": "missing predictions or reference"})
        if predictions.is_file():
            stages["scoring"] = score_predictions(ROOT, out, run_id, args.candidates, cases=cases,
                                                  strategy=STRATEGY, expected_count=len(CASE_IDS))
        else:
            stages["scoring"] = {"status": "not_run", "reason": "missing predictions"}
    passed = all(stage["status"] == "passed" for stage in stages.values())
    summary["overall"] = "passed" if passed else "failed"
    write_json(out / "result.json", summary)
    for name, stage in stages.items():
        if stage["status"] == "failed":
            print(f"[{name}] {stage['reason']}", file=sys.stderr)
    print(f"{summary['overall']}: {out / 'result.json'}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
