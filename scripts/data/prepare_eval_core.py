#!/usr/bin/env python3
"""Download SkillRouter Eval Core and build the canonical Hard candidate file."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import BinaryIO, Iterable


REPO_ID = "pipizhao/SkillRouter-Eval-Core"
DEFAULT_REVISION = "20a03920e7f08d76b67af367350d25ef4468198e"
SCHEMA_VERSION = "1.0"
REQUIRED_CANDIDATE_FIELDS = ("skill_id", "name", "description", "body")
BASE_URL = "https://huggingface.co/datasets"


class PreparationError(RuntimeError):
    """Raised when source data is incomplete or violates the data contract."""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_url(relative_path: str, revision: str) -> str:
    encoded_path = "/".join(
        urllib.parse.quote(part, safe="") for part in relative_path.split("/")
    )
    return f"{BASE_URL}/{REPO_ID}/resolve/{revision}/{encoded_path}?download=true"


def _copy_response(response: BinaryIO, destination: BinaryIO) -> None:
    while True:
        chunk = response.read(1024 * 1024)
        if not chunk:
            return
        destination.write(chunk)


def download_file(
    relative_path: str,
    destination: Path,
    revision: str,
    *,
    force: bool = False,
    retries: int = 3,
) -> None:
    if destination.exists() and destination.stat().st_size > 0 and not force:
        print(f"reuse {destination}")
        return

    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".part")
    url = source_url(relative_path, revision)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ecs282-skill-routing/1.0"},
    )

    for attempt in range(1, retries + 1):
        try:
            print(f"download {relative_path} (attempt {attempt}/{retries})")
            with urllib.request.urlopen(request, timeout=120) as response:
                with temporary.open("wb") as output:
                    _copy_response(response, output)
            if temporary.stat().st_size == 0:
                raise PreparationError(f"downloaded empty file: {relative_path}")
            os.replace(temporary, destination)
            return
        except (OSError, urllib.error.URLError, PreparationError) as error:
            if temporary.exists():
                temporary.unlink()
            if attempt == retries:
                raise PreparationError(
                    f"failed to download {relative_path}: {error}"
                ) from error
            time.sleep(attempt * 2)


def load_json(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as stream:
            value = json.load(stream)
    except (OSError, json.JSONDecodeError) as error:
        raise PreparationError(f"cannot read JSON from {path}: {error}") from error
    if not isinstance(value, dict):
        raise PreparationError(f"expected a JSON object in {path}")
    return value


def hard_parts(source_manifest: dict) -> list[dict]:
    hard = source_manifest.get("hard")
    if not isinstance(hard, dict):
        raise PreparationError("source manifest does not define the Hard tier")
    parts = hard.get("parts")
    if not isinstance(parts, list) or not parts:
        raise PreparationError("source manifest has no Hard tier shards")
    for part in parts:
        if not isinstance(part, dict) or not isinstance(part.get("path"), str):
            raise PreparationError("invalid Hard shard entry in source manifest")
        if not isinstance(part.get("records"), int):
            raise PreparationError("Hard shard entry is missing a record count")
    return parts


def download_sources(raw_dir: Path, revision: str, *, force: bool = False) -> dict:
    download_file("manifest.json", raw_dir / "manifest.json", revision, force=force)
    source_manifest = load_json(raw_dir / "manifest.json")

    for manifest_key, relative_path in (
        ("tasks", "tasks.jsonl"),
        ("relevance", "relevance.json"),
    ):
        download_file(relative_path, raw_dir / relative_path, revision, force=force)
        expected_bytes = source_manifest.get(manifest_key, {}).get("bytes")
        if isinstance(expected_bytes, int):
            actual_bytes = (raw_dir / relative_path).stat().st_size
            if actual_bytes != expected_bytes:
                raise PreparationError(
                    f"{relative_path} has {actual_bytes} bytes; expected {expected_bytes}"
                )

    for part in hard_parts(source_manifest):
        relative_path = part["path"]
        download_file(
            relative_path,
            raw_dir / Path(relative_path),
            revision,
            force=force,
        )
    return source_manifest


def iter_gzip_jsonl(path: Path) -> Iterable[tuple[int, dict]]:
    try:
        with gzip.open(path, "rt", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    raise PreparationError(
                        f"invalid JSON in {path} at line {line_number}: {error}"
                    ) from error
                if not isinstance(value, dict):
                    raise PreparationError(
                        f"expected object in {path} at line {line_number}"
                    )
                yield line_number, value
    except (OSError, EOFError) as error:
        raise PreparationError(f"cannot read gzip shard {path}: {error}") from error


def canonical_candidate(record: dict, source: str) -> dict[str, str]:
    output: dict[str, str] = {}
    for field in REQUIRED_CANDIDATE_FIELDS:
        value = record.get(field)
        if not isinstance(value, str):
            raise PreparationError(
                f"candidate field {field!r} must be a string in {source}"
            )
        output[field] = value
    if not output["skill_id"]:
        raise PreparationError(f"empty skill_id in {source}")
    return output


def inspect_benchmark_files(raw_dir: Path) -> dict[str, int]:
    task_ids: set[str] = set()
    tasks_path = raw_dir / "tasks.jsonl"
    try:
        with tasks_path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                record = json.loads(line)
                if not isinstance(record, dict) or not isinstance(
                    record.get("task_id"), str
                ):
                    raise PreparationError(
                        f"invalid task at {tasks_path}:{line_number}"
                    )
                task_id = record["task_id"]
                if not task_id or task_id in task_ids:
                    raise PreparationError(
                        f"empty or duplicate task_id at {tasks_path}:{line_number}"
                    )
                task_ids.add(task_id)
    except (OSError, json.JSONDecodeError) as error:
        raise PreparationError(f"cannot read tasks from {tasks_path}: {error}") from error

    relevance = load_json(raw_dir / "relevance.json")
    relevance_ids = set(relevance)
    if task_ids != relevance_ids:
        missing_labels = sorted(task_ids - relevance_ids)
        extra_labels = sorted(relevance_ids - task_ids)
        raise PreparationError(
            "task/relevance IDs differ: "
            f"missing labels={missing_labels[:5]}, extra labels={extra_labels[:5]}"
        )
    return {
        "task_count": len(task_ids),
        "relevance_entry_count": len(relevance_ids),
    }


def build_candidate_library(
    raw_dir: Path,
    output_path: Path,
    metadata_path: Path,
    revision: str,
    source_manifest: dict | None = None,
) -> dict:
    source_manifest = source_manifest or load_json(raw_dir / "manifest.json")
    parts = hard_parts(source_manifest)
    benchmark_counts = inspect_benchmark_files(raw_dir)
    expected_records = source_manifest["hard"].get("records")
    if not isinstance(expected_records, int):
        raise PreparationError("Hard tier total record count is missing")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_suffix(output_path.suffix + ".tmp")
    seen_ids: set[str] = set()
    shard_metadata: list[dict] = []
    total_records = 0

    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as output:
            for part in parts:
                shard_path = raw_dir / Path(part["path"])
                if not shard_path.exists():
                    raise PreparationError(f"missing Hard shard: {shard_path}")
                shard_records = 0
                for line_number, record in iter_gzip_jsonl(shard_path):
                    candidate = canonical_candidate(
                        record, f"{part['path']}:{line_number}"
                    )
                    skill_id = candidate["skill_id"]
                    if skill_id in seen_ids:
                        raise PreparationError(f"duplicate skill_id: {skill_id}")
                    seen_ids.add(skill_id)
                    output.write(
                        json.dumps(candidate, ensure_ascii=False, separators=(",", ":"))
                    )
                    output.write("\n")
                    shard_records += 1
                    total_records += 1

                if shard_records != part["records"]:
                    raise PreparationError(
                        f"{part['path']} has {shard_records} records; "
                        f"expected {part['records']}"
                    )
                shard_metadata.append(
                    {
                        "path": part["path"],
                        "records": shard_records,
                        "bytes": shard_path.stat().st_size,
                        "sha256": sha256_file(shard_path),
                    }
                )

        if total_records != expected_records:
            raise PreparationError(
                f"Hard pool has {total_records} records; expected {expected_records}"
            )
        os.replace(temporary, output_path)
    except Exception:
        if temporary.exists():
            temporary.unlink()
        raise

    metadata = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "hard-candidate-library",
        "dataset": {
            "repo_id": REPO_ID,
            "revision": revision,
            "source_url": f"{BASE_URL}/{REPO_ID}/tree/{revision}",
        },
        "candidate_contract": "contracts/v1/candidate.schema.json",
        "fields": list(REQUIRED_CANDIDATE_FIELDS),
        "record_count": total_records,
        "benchmark": benchmark_counts,
        "output": {
            "path": output_path.as_posix(),
            "bytes": output_path.stat().st_size,
            "sha256": sha256_file(output_path),
        },
        "source_files": {
            "manifest.json": {
                "bytes": (raw_dir / "manifest.json").stat().st_size,
                "sha256": sha256_file(raw_dir / "manifest.json"),
            },
            "tasks.jsonl": {
                "bytes": (raw_dir / "tasks.jsonl").stat().st_size,
                "sha256": sha256_file(raw_dir / "tasks.jsonl"),
            },
            "relevance.json": {
                "bytes": (raw_dir / "relevance.json").stat().st_size,
                "sha256": sha256_file(raw_dir / "relevance.json"),
            },
            "hard_shards": shard_metadata,
        },
    }
    temporary_metadata = metadata_path.with_suffix(metadata_path.suffix + ".tmp")
    with temporary_metadata.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(metadata, stream, indent=2, ensure_ascii=False)
        stream.write("\n")
    os.replace(temporary_metadata, metadata_path)
    return metadata


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download SkillRouter Eval Core and prepare the Hard candidate library."
    )
    parser.add_argument("--revision", default=DEFAULT_REVISION)
    parser.add_argument("--raw-dir", type=Path, default=Path("data/raw/eval_core"))
    parser.add_argument(
        "--output", type=Path, default=Path("data/processed/candidates.jsonl")
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=Path("data/manifests/eval_core_hard.json"),
    )
    parser.add_argument(
        "--download-only",
        action="store_true",
        help="Download pinned source files without building candidates.jsonl.",
    )
    parser.add_argument(
        "--skip-download",
        action="store_true",
        help="Build from source files that already exist under --raw-dir.",
    )
    parser.add_argument(
        "--force-download",
        action="store_true",
        help="Replace existing source files with fresh downloads.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.skip_download:
            source_manifest = load_json(args.raw_dir / "manifest.json")
        else:
            source_manifest = download_sources(
                args.raw_dir, args.revision, force=args.force_download
            )
        if args.download_only:
            print(f"download complete: {args.raw_dir}")
            return 0
        metadata = build_candidate_library(
            args.raw_dir,
            args.output,
            args.metadata,
            args.revision,
            source_manifest,
        )
    except PreparationError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1

    print(
        f"prepared {metadata['record_count']} candidates at {args.output} "
        f"(sha256={metadata['output']['sha256']})"
    )
    print(f"metadata: {args.metadata}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
