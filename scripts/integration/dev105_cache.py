"""Build or verify B's full E5 passage cache for the 105-case development experiment."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from scripts.integration.dev15_inputs import TOKENIZER_REVISION, preflight

# Git LFS object ID of model.safetensors at TOKENIZER_REVISION.
WEIGHTS_SHA256 = "a18a44fad1d0b46ded15928144138cff1135d5cc8233bdd90be5f18822de09a7"


def verify_weights(model_dir):
    path = model_dir / "model.safetensors"
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != WEIGHTS_SHA256:
        raise ValueError(f"{path}: E5 weights SHA-256 is {digest}, expected {WEIGHTS_SHA256}")
    return digest


def encoder_settings(cache_dir):
    manifest = json.loads((cache_dir / "manifest.json").read_text(encoding="utf-8"))
    encoder = manifest["encoder"]
    if manifest.get("schema") != 2 or encoder.get("revision") != TOKENIZER_REVISION:
        raise ValueError("expected a schema-2 B cache for the pinned E5 revision")
    return dict(device=encoder["device"], batch_size=encoder["batch_size"], num_threads=encoder["torch_num_threads"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retrieval-repo", "model-dir", "candidates", "cache-dir"):
        parser.add_argument("--" + name, required=True, type=lambda p: Path(p).expanduser().resolve())
    parser.add_argument("--device", default="cpu", help="torch device for passage and query encoding")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--num-threads", type=int, default=6)
    args = parser.parse_args()
    if args.num_threads < 1 or args.batch_size < 1:
        parser.error("batch size and thread count must be positive")
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    preflight(ROOT, args.retrieval_repo, args.model_dir, args.candidates)
    verify_weights(args.model_dir)
    sys.path.insert(0, str(args.retrieval_repo))
    import torch
    from skill_retrieval.core import load_records
    from skill_retrieval.dense import E5Encoder, build_cache

    torch.set_num_threads(args.num_threads)
    encoder = E5Encoder(args.model_dir, TOKENIZER_REVISION, batch_size=args.batch_size, device=args.device)
    records = load_records(args.candidates)
    last_print = 0.0

    def progress(done, total, seconds):
        nonlocal last_print
        now = time.monotonic()
        if done == total or now - last_print >= 30:
            print(f"{done}/{total} passages, {seconds:.0f}s of encoding", flush=True)
            last_print = now

    manifest = build_cache(records, encoder, args.cache_dir, progress=progress)
    print(json.dumps({k: manifest[k] for k in ("rows", "dimension", "matrix_sha256", "reused")}))


if __name__ == "__main__":
    main()
