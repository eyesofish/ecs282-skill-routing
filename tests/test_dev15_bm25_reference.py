import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/integration/reference_bm25.py"
REVISION = "d128750597153bb5987e10b1c3493a34e5a4502a"


class DirectReferenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        # Fail even if the reference tries an absolute path into the integration checkout.
        (self.root / "sitecustomize.py").write_text(textwrap.dedent('''
            import os
            from pathlib import Path
            import sys

            def reject_other_results(event, args):
                if event == "open" and isinstance(args[0], (str, bytes)):
                    forbidden = {"dev_gold.jsonl", "predictions.jsonl", "query-audit.jsonl"}
                    if Path(os.fsdecode(args[0])).name in forbidden:
                        raise AssertionError(f"read forbidden reference input: {args[0]}")
            sys.addaudithook(reject_other_results)
        '''), encoding="utf-8")
        repo = self.root / "B checkout"
        package = repo / "skill_retrieval"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        (package / "api.py").write_text(textwrap.dedent('''
            import json
            from pathlib import Path

            def record(call):
                with Path(__file__).with_name("calls.jsonl").open("a", encoding="utf-8") as out:
                    print(json.dumps(call), file=out)

            class SkillSearch:
                @classmethod
                def from_paths(cls, *, candidates, model_dir, revision, cache_dir):
                    record(["init", str(candidates), str(model_dir), revision, cache_dir])
                    return cls()

                def search(self, query, *, method, top_k):
                    record(["query", query, method, top_k])
                    if query == "raise":
                        raise RuntimeError("unavailable")
                    ids = [f"{query}-{i}" for i in range(20, 0, -1)]
                    return {"ranked_skill_ids": ids, "effective_query": "unused"}
        '''), encoding="utf-8")
        self.calls = package / "calls.jsonl"
        self.cases = self.root / "cases.jsonl"
        self.output = self.root / "reference.jsonl"
        self.pool = self.root / "pool.jsonl"
        self.model = self.root / "local model"
        self.command = [
            sys.executable, str(SCRIPT), "--retrieval-repo", str(repo),
            "--model-dir", str(self.model), "--candidates", str(self.pool),
            "--cases", str(self.cases), "--output", str(self.output),
        ]

    def run_reference(self, requests):
        with self.cases.open("w", encoding="utf-8") as out:
            for i, request in enumerate(requests):
                row = {"case_id": f"c{i}", "current_request": request, "history": []}
                print(json.dumps(row, ensure_ascii=False), file=out)
        return subprocess.run(self.command, cwd=self.root, env={**os.environ, "PYTHONPATH": str(self.root)},
                              capture_output=True,
                              encoding="utf-8", errors="replace", check=False)

    def test_one_index_and_original_query_per_case(self):
        requests = ["  ≤ symbols\n第二行  ", "a second request"]
        process = self.run_reference(requests)
        self.assertEqual(process.returncode, 0, process.stderr)
        calls = [json.loads(line) for line in self.calls.read_text("utf-8").splitlines()]
        self.assertEqual(calls, [
            ["init", str(self.pool), str(self.model), REVISION, None],
            *[["query", request, "bm25", 20] for request in requests],
        ])
        rows = [json.loads(line) for line in self.output.read_text("utf-8").splitlines()]
        self.assertEqual(rows, [
            {"case_id": f"c{i}", "ranked_skill_ids": [f"{query}-{n}" for n in range(20, 0, -1)]}
            for i, query in enumerate(requests)
        ])

    def test_failed_middle_query_is_named_and_later_rows_survive(self):
        process = self.run_reference(["first", "raise", "third"])
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("c1", process.stderr)
        self.assertIn("unavailable", process.stderr)
        rows = [json.loads(line) for line in self.output.read_text("utf-8").splitlines()]
        self.assertEqual([row["case_id"] for row in rows], ["c0", "c2"])
