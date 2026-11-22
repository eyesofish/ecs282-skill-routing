#!/usr/bin/env python3
"""Verify the generated Hard candidate library against its sidecar manifest."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from prepare_eval_core import (  # pylint: disable=import-error
    REQUIRED_CANDIDATE_FIELDS,
    sha256_file,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--candidates",
        type=Path,
        default=Path("data/processed/candidates.jsonl"),
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=Path("data/manifests/eval_core_hard.json"),
    )
    parser.add_argument(
        "--raw-dir", type=Path, default=Path("data/raw/eval_core")
    )
    return parser.parse_args()


def fail(message: str) -> int:
    print(f"FAILED: {message}", file=sys.stderr)
    return 1


def main() -> int:
    args = parse_args()
    if not args.candidates.is_file():
        return fail(f"candidate file not found: {args.candidates}")
    if not args.metadata.is_file():
        return fail(f"metadata file not found: {args.metadata}")

    try:
        metadata = json.loads(args.metadata.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        return fail(f"cannot read metadata: {error}")

    expected_fields = set(REQUIRED_CANDIDATE_FIELDS)
    expected_count = metadata.get("record_count")
    expected_output = metadata.get("output", {})
    seen_ids: set[str] = set()
    count = 0

    try:
        with args.candidates.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    return fail(f"blank record at line {line_number}")
                record = json.loads(line)
                if not isinstance(record, dict):
                    return fail(f"line {line_number} is not a JSON object")
                if set(record) != expected_fields:
                    return fail(
                        f"line {line_number} fields are {sorted(record)}; "
                        f"expected {sorted(expected_fields)}"
                    )
                if any(not isinstance(record[field], str) for field in expected_fields):
                    return fail(f"line {line_number} contains a non-string field")
                skill_id = record["skill_id"]
                if not skill_id:
                    return fail(f"empty skill_id at line {line_number}")
                if skill_id in seen_ids:
                    return fail(f"duplicate skill_id {skill_id!r} at line {line_number}")
                seen_ids.add(skill_id)
                count += 1
    except (OSError, json.JSONDecodeError) as error:
        return fail(f"cannot read candidate JSONL: {error}")

    if count != expected_count:
        return fail(f"record count is {count}; expected {expected_count}")
    actual_bytes = args.candidates.stat().st_size
    if actual_bytes != expected_output.get("bytes"):
        return fail(f"file size is {actual_bytes}; expected {expected_output.get('bytes')}")
    actual_hash = sha256_file(args.candidates)
    if actual_hash != expected_output.get("sha256"):
        return fail(
            f"SHA-256 is {actual_hash}; expected {expected_output.get('sha256')}"
        )

    source_files = metadata.get("source_files", {})
    expected_sources = [
        ("manifest.json", source_files.get("manifest.json", {})),
        ("tasks.jsonl", source_files.get("tasks.jsonl", {})),
        ("relevance.json", source_files.get("relevance.json", {})),
    ]
    expected_sources.extend(
        (entry.get("path", ""), entry)
        for entry in source_files.get("hard_shards", [])
    )
    for relative_path, expected in expected_sources:
        source_path = args.raw_dir / Path(relative_path)
        if not relative_path or not source_path.is_file():
            return fail(f"source file not found: {source_path}")
        if source_path.stat().st_size != expected.get("bytes"):
            return fail(f"source file size mismatch: {source_path}")
        if sha256_file(source_path) != expected.get("sha256"):
            return fail(f"source file SHA-256 mismatch: {source_path}")

    print("candidate library verification passed")
    print(f"records: {count}")
    print(f"unique skill IDs: {len(seen_ids)}")
    print(f"bytes: {actual_bytes}")
    print(f"sha256: {actual_hash}")
    print(f"dataset revision: {metadata['dataset']['revision']}")
    print(f"tasks: {metadata['benchmark']['task_count']}")
    print(f"relevance entries: {metadata['benchmark']['relevance_entry_count']}")
    print(f"verified source files: {len(expected_sources)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
