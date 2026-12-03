#!/usr/bin/env python3
"""Build kaggle_stage2_bundle.zip: everything Kaggle needs to generate histories.

Upload the ZIP as a private Kaggle dataset and attach it to the notebook with
"Add Input". Rebuild and re-upload it after every code, prompt, or config
change; never edit files inside the Kaggle session.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INCLUDE = (
    "requirements-kaggle.txt",
    "data/config/*.json",
    "data/stage2/*.jsonl",
    "data/stage2/*.json",
    # v3.3 style numbers, compared with each new run in the dev15 notebook.
    "data/stage2/provisional/dev15_v3.3_style_report.json",
    "prompts/history/v3/*",
    "scripts/__init__.py",
    "scripts/data/*.py",
    "src/__init__.py",
    "src/evaluation/*.py",
)
# Fixed timestamp so the same inputs always produce the same ZIP bytes.
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def bundle_files() -> list[Path]:
    files: set[Path] = set()
    for pattern in INCLUDE:
        files.update(path for path in ROOT.glob(pattern) if path.is_file())
    return sorted(files)


def build(output: Path) -> dict:
    files = bundle_files()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix(), FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, path.read_bytes())
    config = json.loads((ROOT / "data/config/history_generation_v1.json").read_text("utf-8"))
    return {
        "bundle": str(output),
        "files": len(files),
        "config_id": config["config_id"],
        "sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "kaggle_stage2_bundle.zip")
    summary = build(parser.parse_args().output)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
