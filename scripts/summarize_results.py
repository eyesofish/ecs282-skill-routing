"""Copy only compact measured reports into version-controlled report paths."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    target = ROOT / "reports/person_b"
    target.mkdir(parents=True, exist_ok=True)
    test_log = (ROOT / ".cache/final-tests.log").read_text()
    assert "\nOK\n" in test_log and "skipped=" not in test_log
    count = int(re.search(r"Ran (\d+) tests", test_log).group(1))
    assert count == 32
    verification = (ROOT / ".cache/dataset-verification.log").read_text()
    assert "candidate library verification passed" in verification and "records: 79141" in verification
    example = json.loads((ROOT / ".cache/python-example-response.json").read_text())
    assert example["pool_size"] == 79141 and len(example["ranked_skill_ids"]) == len(set(example["ranked_skill_ids"])) == 20
    sizes = {name: sum(p.stat().st_size for p in (ROOT / name).rglob("*") if p.is_file())
             for name in (".venv", ".models", ".cache")}
    assert sum(sizes.values()) < 5_000_000_000
    checks = {"date": "2026-11-17", "tests_passed": count, "model_free_tests": 25,
              "real_e5_tests": 7, "skipped": 0, "a_candidate_verifier_passed": True,
              "python_rrf_example_full_pool_passed": True, "go_invocation_verified": False,
              "measurement_implementation_commit": "267d818d3fb9d6a77056e8abc1ba97f7238c1201",
              "storage_logical_bytes": sizes, "storage_total_logical_bytes": sum(sizes.values())}
    (target / "checks.json").write_text(json.dumps(checks, indent=2) + "\n")
    sources = {"full-cache.json": "full-cache-report.json", "full-dev.json": "full-dev/summary.json",
               "stage1-bm25.json": "stage1-bm25/summary.json", "data-preparation.json": "dataset-preparation-timing.json"}
    for name, source in sources.items():
        value = json.loads((ROOT / ".cache" / source).read_text())
        (target / name).write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    full = json.loads((target / "full-dev.json").read_text())
    cache = json.loads((target / "full-cache.json").read_text())
    assert full["pool_size"] == cache["rows"] == 79141
    assert cache["all_finite"] and cache["all_normalized"]
    assert all(result["complete"] for result in full["methods"].values())
    stage1 = json.loads((target / "stage1-bm25.json").read_text())
    preparation = json.loads((target / "data-preparation.json").read_text())
    lines = ["# Person B full-corpus validation and dev results", "",
             "Run on 2026-11-17. These results use **all 79,141 candidates**, not the earlier toy fixture.", "",
             "Settings and immutable A/C, dataset and model revisions: `../experiments/person_b_v2.json`.",
             "Usage, exact commands, prediction format and external dependencies: [B_HANDOFF.md](B_HANDOFF.md).", "",
             "## Full-corpus checks", "",
             "A's pinned preparation/verification scripts passed exact size, SHA-256, 79,141-record and unique-ID checks.",
             f"All {cache['rows']:,} x {cache['shape'][1]} float32 vectors were encoded and stored in original row order.",
             f"Full matrix scan: finite and normalized; norm range {cache['norm_min']:.8f}–{cache['norm_max']:.8f}.",
             f"Matrix size: {cache['matrix_bytes']:,} bytes. Five real rows were re-encoded to check scatter/ID alignment.",
             "A fresh process successfully loaded and reused the full cache with passage encoding patched to fail if called.",
             "All three methods returned 20 legal, unique, score-ordered IDs for every one of the 15 dev cases.", "",
             "## Separate preparation and initialization timings", "",
             f"A canonical rebuild from existing pinned raw shards: {preparation['elapsed_s']:.3f} s.",
             "Initial network download was successful but not separately timed (no fabricated download timing).",
             f"Full skill encoding: {cache['skill_encoding_s']:.3f} s; cache build including hashing/write: {cache['cache_build_or_reuse_s']:.3f} s.",
             "Encoding was a CPU background build while light implementation/test work continued; it is not a dedicated throughput benchmark.", "",
             "| Phase in fresh dev process | Seconds |", "|---|---:|"]
    lines += [f"| {key} | {value:.4f} |" for key, value in full["initialization_timings_s"].items()]
    lines += ["", "## Warm query latency on the full pool", "",
              "CPU, 6 PyTorch threads; 15 real dev queries, 2 warmup passes (30 calls) then 5 repeats (75 timed calls) per method.",
              "Methods run sequentially with no concurrent B build/test job. Linear p50/p95, top_k=20.",
              "E5 includes query encoding; RRF includes both top100 searches plus fusion. Token preparation and result construction are timed.",
              "CPU calls and NumPy results are synchronous; no outstanding accelerator work remains outside timing.", "",
              "| Method | p50 (ms) | p95 (ms) | Samples |", "|---|---:|---:|---:|"]
    for method, result in full["methods"].items():
        bench = result["benchmark"]
        lines.append(f"| {method} | {bench['p50_ms']:.3f} | {bench['p95_ms']:.3f} | {bench['sample_count']} |")
    lengths = full["methods"]["bm25"]["benchmark"]["query_lengths"]
    lines += ["", f"Query lengths including prefix/special tokens: min {lengths['min']}, median {lengths['p50']:.1f}, max {lengths['max']}.",
              f"Truncated {lengths['truncation_count']}/15 ({lengths['truncation_rate']:.1%}) to 256 tokens identically for all methods.",
              "This is warmed sequential local latency, not service throughput; these 15 dev requests do not establish test-set performance.", "",
              "## A's evaluator results (Query Only)", "",
              "| Split/run | Complete cases | Hit@1 | Hit@5 | MRR@20 | NDCG@10 |", "|---|---:|---:|---:|---:|---:|"]
    metrics = stage1["aggregate"]
    lines.append(f"| Stage1 BM25 | 5/5 | {metrics['Hit@1']:.4f} | {metrics['Hit@5']:.4f} | {metrics['MRR@20']:.4f} | {metrics['NDCG@10']:.4f} |")
    for method, result in full["methods"].items():
        metrics = result["aggregate"]
        lines.append(f"| Dev {method} | 15/15 | {metrics['Hit@1']:.4f} | {metrics['Hit@5']:.4f} | {metrics['MRR@20']:.4f} | {metrics['NDCG@10']:.4f} |")
    lines += ["", "Every run passed A's completeness/ID validation with no errors, missing, duplicate or invalid cases.",
              "Only current_request enters retrieval. Gold labels are read only by A's unchanged scorer subprocess.",
              "No test-set tuning, prefix-based ranking, formal history generation or paid rewrite call was performed.", "",
              "## Runtime and evidence", "", "```json", json.dumps(full["environment"], indent=2), "```", "",
              "Compact machine-readable evidence: `../reports/person_b/`. Raw predictions, token audits and timing samples remain ignored in `.cache/full-dev/`.",
              "32 tests passed with no skips (25 model-free + 7 actual E5 tests), including Chinese/English and 255/256/257-token boundaries.",
              "A candidate verifier and the standalone real full-pool RRF Python example also passed; pip check found no broken requirements.",
              f"Local dependency/model/cache logical file sizes total {sum(sizes.values()) / 1e9:.3f} GB, below the 5 GB limit.",
              "Low-level measured implementation commit: `267d818d3fb9d6a77056e8abc1ba97f7238c1201`.", "",
              "## Remaining external dependencies", "",
              "Python Query Only retrieval → A prediction contract → A scorer is complete. **Go invocation remains unverified.**",
              "At the inspected C commit there is no real adapter or callable rewrite implementation; A has no fixed official history-case artifact.",
              "Go/Python adaptation and rewritten/history comparisons await those owners' artifacts. These runs are not described as full A/B/C integration.", ""]
    (ROOT / "docs/person-b-full-results.md").write_text("\n".join(lines), encoding="utf-8")
    print("Wrote compact reports only; no labels, cases, raw predictions or vectors copied")


if __name__ == "__main__":
    main()
