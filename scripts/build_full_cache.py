"""Build/reuse the real pinned full corpus cache, with progress and complete vector QA."""
import json
import time
from pathlib import Path

import numpy as np

from skill_retrieval import load_records
from skill_retrieval.core import document
from skill_retrieval.dense import E5Encoder, build_cache, file_hash, load_cache

ROOT = Path(__file__).resolve().parents[1]
MODEL_REVISION = "d128750597153bb5987e10b1c3493a34e5a4502a"


def main():
    import torch

    torch.set_num_threads(6)
    expected = json.loads((ROOT / ".cache/teammates/a/data/manifests/eval_core_hard.json").read_text())
    candidate_path = ROOT / ".cache/dataset/candidates.jsonl"
    assert file_hash(candidate_path) == expected["output"]["sha256"], "candidate hash mismatch"
    started = time.perf_counter()
    records = load_records(candidate_path)
    data_load = time.perf_counter() - started
    assert len(records) == 79141 == len({r["skill_id"] for r in records})
    started = time.perf_counter()
    encoder = E5Encoder(ROOT / ".models/multilingual-e5-base", MODEL_REVISION, batch_size=32)
    model_load = time.perf_counter() - started
    cache = ROOT / ".cache/full-e5"
    started = time.perf_counter()
    last_print = [0.0]

    def progress(done, total, encoding_seconds):
        now = time.perf_counter()
        info = {"completed": done, "total": total, "skill_encoding_s": encoding_seconds,
                "elapsed_s": now - started}
        (ROOT / ".cache/full-build-progress.json").write_text(json.dumps(info))
        if now - last_print[0] >= 30 or done == total:
            print(json.dumps(info), flush=True)
            last_print[0] = now

    manifest = build_cache(records, encoder, cache, progress=progress)
    build_seconds = time.perf_counter() - started
    matrix = load_cache(records, encoder, cache)
    norms = np.linalg.norm(matrix, axis=1)
    assert matrix.shape == (79141, 768)
    assert np.isfinite(matrix).all() and np.allclose(norms, 1, atol=1e-4)
    positions = [0, 123, 4096, 40000, 79140]
    check = encoder.encode_passages([document(records[i]) for i in positions])
    np.testing.assert_allclose(matrix[positions], check, atol=3e-6, rtol=1e-4)
    report = {"dataset": expected["dataset"], "candidate_sha256": expected["output"]["sha256"],
              "rows": len(records), "unique_ids": len({r["skill_id"] for r in records}),
              "shape": list(matrix.shape), "all_finite": True, "all_normalized": True,
              "norm_min": float(norms.min()), "norm_max": float(norms.max()),
              "alignment_reencoded_rows": positions, "reused": manifest["reused"],
              "data_load_s": data_load, "model_load_and_hash_s": model_load,
              "cache_build_or_reuse_s": build_seconds, "skill_encoding_s": manifest["skill_encoding_s"],
              "encoder": encoder.signature, "matrix_bytes": matrix.nbytes}
    (ROOT / ".cache/full-cache-report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
