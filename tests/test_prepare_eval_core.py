from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from pathlib import Path

from scripts.data.prepare_eval_core import PreparationError, build_candidate_library


ROOT = Path(__file__).resolve().parents[1]
TEST_TEMP = ROOT / ".test-tmp"


def candidate(skill_id: str) -> dict[str, str]:
    return {
        "skill_id": skill_id,
        "name": f"Name {skill_id}",
        "description": f"Description {skill_id}",
        "body": f"Body {skill_id}",
        "source": "test-only-extra-field",
    }


class PrepareEvalCoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_TEMP.mkdir(parents=True, exist_ok=True)

    @classmethod
    def tearDownClass(cls) -> None:
        if TEST_TEMP.exists():
            TEST_TEMP.rmdir()

    def make_source(self, root: Path, records: list[dict[str, str]]) -> dict:
        (root / "hard").mkdir(parents=True)
        shard = root / "hard" / "part-00000.jsonl.gz"
        with gzip.open(shard, "wt", encoding="utf-8", newline="\n") as stream:
            for record in records:
                stream.write(json.dumps(record))
                stream.write("\n")
        manifest = {
            "hard": {
                "records": len(records),
                "parts": [
                    {"path": "hard/part-00000.jsonl.gz", "records": len(records)}
                ],
            }
        }
        (root / "manifest.json").write_text(json.dumps(manifest), "utf-8")
        (root / "tasks.jsonl").write_text(
            json.dumps({"task_id": "test-task"}) + "\n", "utf-8"
        )
        (root / "relevance.json").write_text(
            json.dumps({"test-task": {"core_gt_ids": ["a"]}}) + "\n", "utf-8"
        )
        return manifest

    def test_builds_canonical_candidates_and_metadata(self) -> None:
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as temporary:
            root = Path(temporary)
            manifest = self.make_source(root, [candidate("a"), candidate("b")])
            output = root / "processed" / "candidates.jsonl"
            metadata_path = root / "manifests" / "metadata.json"
            metadata = build_candidate_library(
                root, output, metadata_path, "test-revision", manifest
            )
            records = [json.loads(line) for line in output.read_text("utf-8").splitlines()]
            self.assertEqual(metadata["record_count"], 2)
            self.assertEqual(metadata["benchmark"]["task_count"], 1)
            self.assertEqual([record["skill_id"] for record in records], ["a", "b"])
            self.assertEqual(
                set(records[0]), {"skill_id", "name", "description", "body"}
            )
            self.assertTrue(metadata_path.exists())

    def test_rejects_duplicate_skill_ids(self) -> None:
        with tempfile.TemporaryDirectory(dir=TEST_TEMP) as temporary:
            root = Path(temporary)
            manifest = self.make_source(root, [candidate("duplicate"), candidate("duplicate")])
            with self.assertRaisesRegex(PreparationError, "duplicate skill_id"):
                build_candidate_library(
                    root,
                    root / "candidates.jsonl",
                    root / "metadata.json",
                    "test-revision",
                    manifest,
                )


if __name__ == "__main__":
    unittest.main()
