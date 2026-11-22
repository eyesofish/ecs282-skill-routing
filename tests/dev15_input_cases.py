"""Unit cases for dev15 workspace reservation, cohort identity and input preflight."""

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.integration import dev15_inputs as inputs


ROOT = Path(__file__).resolve().parents[1]


def jsonl(records):
    return b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8") for row in records)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True,
    ).stdout.strip()


def make_repo(root, files):
    git(root, "init", "--quiet")
    for path, body in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body)
    git(root, "add", ".")
    git(root, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "--quiet", "-m", "Pinned test version")
    return git(root, "rev-parse", "HEAD")


class WorkspaceTests(unittest.TestCase):
    def test_four_path_arguments_resolve_without_splitting_spaces(self):
        args = inputs.parse_args([
            "--retrieval-repo", "my retrieval", "--model-dir", "local tokenizer",
            "--candidates", "raw assets/pool.jsonl", "--output-dir", "new runs/first",
        ])
        for value, relative in (
            (args.retrieval_repo, "my retrieval"), (args.model_dir, "local tokenizer"),
            (args.candidates, "raw assets/pool.jsonl"), (args.output_dir, "new runs/first"),
        ):
            self.assertEqual(value, Path(relative).resolve())

    def test_fresh_directory_reserved_exclusively_with_runner_path_free(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "runs" / "new run"
            inputs.reserve_workspace(path)
            self.assertTrue(path.is_dir())
            self.assertFalse((path / "runner").exists())
            with self.assertRaises(FileExistsError):
                inputs.reserve_workspace(path)
            sentinel = path / "sentinel"
            sentinel.write_bytes(b"previous evidence")
            with self.assertRaises(FileExistsError):
                inputs.reserve_workspace(path)
            self.assertEqual(sentinel.read_bytes(), b"previous evidence")


class CohortTests(unittest.TestCase):
    def test_official_cases_pass_and_preserve_public_case_order(self):
        path = ROOT / inputs.CASES
        ids = inputs.read_cohort(path)
        self.assertEqual(len(set(ids)), 15)
        self.assertEqual(ids, [json.loads(line)["case_id"] for line in path.read_bytes().splitlines()])

    def test_subset_and_replacement_do_not_match_fixed_cohort(self):
        rows = [json.loads(line) for line in (ROOT / inputs.CASES).read_bytes().splitlines()]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "changed.jsonl"
            for records in (rows[:-1], [dict(rows[0], case_id="replacement"), *rows[1:]]):
                with self.subTest(count=len(records)):
                    path.write_bytes(jsonl(records))
                    with self.assertRaisesRegex(ValueError, "SHA-256"):
                        inputs.read_cohort(path)

    def test_each_cohort_rule_is_checked_with_a_matching_digest(self):
        rows = [dict(case_id=str(i), split="dev", condition_id="no-history", history=[])
                for i in range(15)]
        changes = [("case_id", "1", "duplicate"), ("split", "test", "split"),
                   ("condition_id", "history", "condition_id"), ("history", ["turn"], "history"),
                   ("case_id", "", "case_id")]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "synthetic.jsonl"
            for field, value, reason in changes:
                with self.subTest(field=field, value=value):
                    raw = jsonl([dict(rows[0], **{field: value}), *rows[1:]])
                    path.write_bytes(raw)
                    with self.assertRaisesRegex(ValueError, reason):
                        inputs.read_cohort(path, expected_sha256=digest(raw))
            raw = jsonl(rows[:-1])
            path.write_bytes(raw)
            with self.assertRaisesRegex(ValueError, "15"):
                inputs.read_cohort(path, expected_sha256=digest(raw))

    def test_change_to_evaluator_gold_or_contract_fails_version_check(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = {
                "src/__init__.py": b"", "src/evaluation/evaluate_predictions.py": b"# code",
                "contracts/v1/prediction.schema.json": b"{}", inputs.GOLD: b"opaque labels",
                inputs.CANDIDATE_MANIFEST: b"{}",
            }
            revision = make_repo(root, files)
            inputs.check_evaluator(root, revision)
            for rel, original in files.items():
                with self.subTest(path=rel):
                    (root / rel).write_bytes(b"changed")
                    with self.assertRaisesRegex(ValueError, "pinned"):
                        inputs.check_evaluator(root, revision)
                    (root / rel).write_bytes(original)


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_candidate_order_count_and_fingerprint(self):
        path = self.root / "pool.jsonl"
        original = [{"skill_id": "α"}, {"skill_id": "Alpha"}]
        raw = jsonl(original)
        path.write_bytes(raw)
        self.assertEqual(inputs.read_candidates(path, 2, digest(raw)), {"α", "Alpha"})
        with self.assertRaisesRegex(ValueError, "count"):
            inputs.read_candidates(path, 3, digest(raw))
        path.write_bytes(jsonl(original[::-1]))
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            inputs.read_candidates(path, 2, digest(raw))

    def test_candidate_ids_must_be_unique_nonempty_strings(self):
        for ids, reason in ((["a", "a"], "duplicate"), ([""], "skill_id"), ([42], "skill_id")):
            with self.subTest(ids=ids):
                raw = jsonl([{"skill_id": value} for value in ids])
                path = self.root / "candidates.jsonl"
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, reason):
                    inputs.read_candidates(path, len(ids), digest(raw))

    def test_tokenizer_pins_every_file_and_accepts_download_metadata(self):
        expected = {}
        for name in inputs.TOKENIZER_HASHES:
            data = name.encode()
            (self.root / name).write_bytes(data)
            expected[name] = digest(data)
        cache = self.root / ".cache" / "huggingface"
        cache.mkdir(parents=True)
        (cache / "download.lock").touch()
        self.assertEqual(inputs.check_tokenizer(self.root, expected), expected)
        override = self.root / "added_tokens.json"
        override.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "added_tokens"):
            inputs.check_tokenizer(self.root, expected)
        override.unlink()
        for name in expected:
            with self.subTest(name=name):
                path = self.root / name
                path.unlink()
                with self.assertRaisesRegex(FileNotFoundError, name):
                    inputs.check_tokenizer(self.root, expected)
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, name):
                    inputs.check_tokenizer(self.root, expected)
                path.write_bytes(name.encode())

    def test_retrieval_requires_fixed_revision_and_clean_package(self):
        source = self.root / "skill_retrieval" / "api.py"
        revision = make_repo(self.root, {"skill_retrieval/api.py": b"# clean"})
        (self.root / "unrelated.txt").write_text("allowed", encoding="utf-8")
        self.assertEqual(inputs.check_retrieval(self.root, revision), revision)
        with self.assertRaisesRegex(ValueError, "revision"):
            inputs.check_retrieval(self.root, "0" * 40)
        source.write_bytes(b"# local change")
        with self.assertRaisesRegex(ValueError, "api.py"):
            inputs.check_retrieval(self.root, revision)
        source.write_bytes(b"# clean")
        (source.parent / "extra.py").touch()
        with self.assertRaisesRegex(ValueError, "extra.py"):
            inputs.check_retrieval(self.root, revision)
        (self.root / ".gitignore").write_text("extra.py\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "extra.py"):
            inputs.check_retrieval(self.root, revision)
        (source.parent / "extra.py").unlink()
        cache = source.parent / "__pycache__"
        cache.mkdir()
        (cache / "api.cpython-312.pyc").touch()
        self.assertEqual(inputs.check_retrieval(self.root, revision), revision)
        with self.assertRaisesRegex(ValueError, "root"):
            inputs.check_retrieval(source.parent, revision)
