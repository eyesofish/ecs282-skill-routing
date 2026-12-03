"""Verify the fixed dev15 inputs before either BM25 process starts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path


CASES = Path("data/stage2/dev_no_history_cases.jsonl")
GOLD = Path("data/stage2/dev_gold.jsonl")
CANDIDATE_MANIFEST = Path("data/manifests/eval_core_hard.json")
CASES_SHA256 = "9c1c5a48af6f8eeb4aac80a93dd0fba3cd120cd37e24b1c96f188a95b9b45743"
EVALUATOR_COMMIT = "e377ecedfa4442e8cb519034ae6ad0162ddf058e"
RETRIEVAL_COMMIT = "e37ffff7a6b27c256b023fd8f1659e0f7fb5248e"
RUNNER_SOURCE_COMMIT = "16b4129e638844aa9356cdfcb933dd9e3b19053f"
TOKENIZER_REVISION = "d128750597153bb5987e10b1c3493a34e5a4502a"
TOKENIZER_HASHES = {
    "config.json": "9dab198f24c8c0879e481cf7822005d5ecbceedbacb390ffafa594e28d31bac4",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    "special_tokens_map.json": "06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f",
    "tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
    "tokenizer_config.json": "efb5c0d09722e5fe59a462cd2a9976ee216d55b037597d997cd3fe833216da15",
}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run and score the 15-case Query Only BM25 baseline.")
    for option, help_text in (
        ("--retrieval-repo", "checkout of the pinned B retrieval revision"),
        ("--model-dir", "local tokenizer snapshot"),
        ("--candidates", "canonical Hard candidate JSONL"),
        ("--output-dir", "new directory for this run"),
    ):
        parser.add_argument(option, required=True, type=Path, help=help_text)
    args = parser.parse_args(argv)
    for name, path in vars(args).items():
        setattr(args, name, path.expanduser().resolve())
    return args


def reserve_workspace(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=False)


def offline_env() -> dict[str, str]:
    """Give offline tools their usual environment without the paid API credential."""
    return {k: v for k, v in os.environ.items() if k.upper() != "DEEPSEEK_API_KEY"}


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True,
        encoding="utf-8", errors="replace", env=offline_env(),
    )
    if result.returncode:
        raise ValueError(f"cannot verify Git checkout {root}: {result.stderr.strip()}")
    return result.stdout.strip()


def _check_pinned_paths(root: Path, revision: str, *paths: str) -> None:
    # Include working-tree, staged and committed drift as well as newly added modules.
    changed = _git(root, "diff", "--no-ext-diff", "--name-only", revision, "--", *paths)
    extra = _git(root, "ls-files", "--others", "--exclude=__pycache__/", "--", *paths)
    if changed or extra:
        details = "\n".join(filter(None, [changed, extra]))
        raise ValueError(f"files differ from pinned revision {revision} in {root}: {details}")


def check_evaluator(root: Path, revision: str = EVALUATOR_COMMIT) -> None:
    _check_pinned_paths(root, revision, "src/__init__.py", "src/evaluation", "contracts/v1",
                        GOLD.as_posix(), CANDIDATE_MANIFEST.as_posix())


def check_retrieval(root: Path, revision: str = RETRIEVAL_COMMIT) -> str:
    if Path(_git(root, "rev-parse", "--show-toplevel")).resolve() != root.resolve():
        raise ValueError(f"retrieval path must be the root of the B checkout: {root}")
    actual = _git(root, "rev-parse", "HEAD")
    if actual != revision:
        raise ValueError(f"retrieval revision is {actual}, expected {revision}")
    _check_pinned_paths(root, revision, "skill_retrieval")
    if not (root / "skill_retrieval/api.py").is_file():
        raise ValueError(f"missing skill_retrieval/api.py in {root}")
    return actual


def _json_object(line: bytes, path: Path, number: int) -> dict:
    try:
        record = json.loads(line.decode("utf-8"))
    except ValueError as error:
        raise ValueError(f"invalid UTF-8 JSON at {path}:{number}: {error}") from error
    if not isinstance(record, dict):
        raise ValueError(f"expected a JSON object at {path}:{number}")
    return record


def read_cohort(path: Path, expected_sha256: str = CASES_SHA256) -> list[str]:
    data = path.read_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected_sha256:
        raise ValueError(f"case file SHA-256 is {actual}, expected {expected_sha256}: {path}")
    ids = []
    for number, line in enumerate(data.splitlines(), 1):
        case = _json_object(line, path, number)
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            raise ValueError(f"invalid case_id at {path}:{number}")
        if case_id in ids:
            raise ValueError(f"duplicate case_id {case_id!r} at {path}:{number}")
        for field, expected in (("split", "dev"), ("condition_id", "no-history"), ("history", [])):
            if case.get(field) != expected:
                raise ValueError(f"{case_id}: expected {field}={expected!r}")
        ids.append(case_id)
    if len(ids) != 15:
        raise ValueError(f"expected 15 dev cases, found {len(ids)}")
    return ids


def read_candidates(path: Path, expected_count: int, expected_sha256: str) -> set[str]:
    digest = hashlib.sha256()
    ids: set[str] = set()
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            digest.update(line)
            skill_id = _json_object(line, path, number).get("skill_id")
            if not isinstance(skill_id, str) or not skill_id:
                raise ValueError(f"invalid skill_id at {path}:{number}")
            if skill_id in ids:
                raise ValueError(f"duplicate skill_id {skill_id!r} at {path}:{number}")
            ids.add(skill_id)
    if len(ids) != expected_count:
        raise ValueError(f"candidate count is {len(ids)}, expected {expected_count}: {path}")
    actual = digest.hexdigest()
    if actual != expected_sha256:
        raise ValueError(f"candidate SHA-256 is {actual}, expected {expected_sha256}: {path}")
    return ids


def check_tokenizer(model_dir: Path, expected: dict[str, str] = TOKENIZER_HASHES) -> dict[str, str]:
    if (model_dir / "added_tokens.json").exists():
        raise ValueError(f"unexpected tokenizer override: {model_dir / 'added_tokens.json'}")
    hashes = {}
    for name, pinned in expected.items():
        path = model_dir / name
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != pinned:
            raise ValueError(f"tokenizer SHA-256 is {actual}, expected {pinned}: {path}")
        hashes[name] = actual
    return hashes


def preflight(
    root: Path, retrieval_repo: Path, model_dir: Path, candidates: Path,
) -> tuple[list[str], set[str], dict]:
    check_evaluator(root)
    case_ids = read_cohort(root / CASES)
    candidate_ids, identity = retrieval_inputs(root, retrieval_repo, model_dir, candidates)
    identity.update(runner_source_commit=RUNNER_SOURCE_COMMIT, evaluator_commit=EVALUATOR_COMMIT,
                    cases_sha256=CASES_SHA256)
    return case_ids, candidate_ids, identity


def retrieval_inputs(root: Path, retrieval_repo: Path, model_dir: Path, candidates: Path,
                     revision: str = RETRIEVAL_COMMIT) -> tuple[set[str], dict]:
    """Check the candidate pool, tokenizer and B checkout independently of cases and gold."""
    retrieval_commit = check_retrieval(retrieval_repo, revision)
    tokenizer_hashes = check_tokenizer(model_dir)
    manifest = json.loads((root / CANDIDATE_MANIFEST).read_text(encoding="utf-8"))
    expected = manifest["output"]
    candidate_ids = read_candidates(candidates, manifest["record_count"], expected["sha256"])
    actual_bytes = candidates.stat().st_size
    if actual_bytes != expected["bytes"]:
        raise ValueError(f"candidate file size is {actual_bytes}, expected {expected['bytes']}")
    identity = {
        "integration_commit": _git(root, "rev-parse", "HEAD"),
        "integration_changes": _git(root, "status", "--porcelain", "--", "cmd/runner",
                                    "internal/runner", "contracts", "go.mod", "go.sum",
                                    "scripts/integration").splitlines(),
        "retrieval_commit": retrieval_commit,
        "dataset_revision": manifest["dataset"]["revision"],
        "candidate_count": len(candidate_ids),
        "candidate_bytes": actual_bytes,
        "candidate_sha256": expected["sha256"],
        "tokenizer_revision": TOKENIZER_REVISION,
        "tokenizer_sha256": tokenizer_hashes,
    }
    return candidate_ids, identity
