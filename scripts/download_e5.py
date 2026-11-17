"""Download only the approved E5 files, keeping all outputs inside the project."""
import hashlib
import json
import os
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FILES = ("config.json", "sentencepiece.bpe.model", "special_tokens_map.json",
         "tokenizer.json", "tokenizer_config.json", "model.safetensors")
LIMIT = 5_000_000_000


def directory_size(path):
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def main():
    metadata = json.loads((ROOT / ".cache/e5-repository-metadata.json").read_text())
    revision = metadata["sha"]
    entries = {v["rfilename"]: v for v in metadata["siblings"]}
    destination = ROOT / ".models/multilingual-e5-base"
    destination.mkdir(parents=True, exist_ok=True)
    if not destination.resolve().is_relative_to(ROOT):
        raise RuntimeError("destination escapes project")
    # Conservatively include a complete new copy of the model in the estimate.
    current = sum(directory_size(ROOT / d) for d in (".venv", ".models", ".cache"))
    estimate = current + sum(entries[name]["size"] for name in FILES) + 200_000_000
    if estimate > LIMIT:
        raise RuntimeError("project setup estimated to exceed 5 GB; ask user before proceeding")
    print(json.dumps({"revision": revision, "projected_bytes": estimate,
                      "download_bytes": sum(entries[n]["size"] for n in FILES)}), flush=True)
    checksums = {}
    for name in FILES:
        target = destination / name
        partial = destination / (name + ".part")
        info = entries[name]
        digest = hashlib.sha256()
        received = 0
        url = "https://huggingface.co/intfloat/multilingual-e5-base/resolve/" + revision + "/" + name
        with urllib.request.urlopen(url, timeout=120) as source, partial.open("wb") as output:
            while True:
                chunk = source.read(4 * 1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                digest.update(chunk)
                received += len(chunk)
                if received // 100_000_000 != (received - len(chunk)) // 100_000_000:
                    print(name + ": " + str(received) + " bytes", flush=True)
        if received != info["size"]:
            raise RuntimeError("download size mismatch for " + name)
        expected = info.get("lfs", {}).get("sha256")
        if expected and digest.hexdigest() != expected:
            raise RuntimeError("download SHA-256 mismatch for " + name)
        os.replace(partial, target)
        checksums[name] = {"bytes": received, "sha256": digest.hexdigest()}
        print("Downloaded and verified " + name, flush=True)
    (ROOT / ".cache/e5-download-report.json").write_text(json.dumps({
        "revision": revision, "files": checksums}, indent=2) + "\n")


if __name__ == "__main__":
    main()
