import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest


BRIDGE = Path(__file__).resolve().parents[1] / "internal" / "runner" / "bm25_bridge.py"


class BridgeTest(unittest.TestCase):
    def run_bridge(self, checkout, requests, env=None):
        return subprocess.run(
            [sys.executable, "-B", "-u", "-X", "utf8", "-c", BRIDGE.read_text(encoding="utf-8"),
             "--retrieval-repo", str(checkout), "--candidates", "skills.jsonl",
             "--model-dir", "local-tokenizer"],
            input=requests, capture_output=True, encoding="utf-8", timeout=15,
            env=env,
        )

    def test_single_initialization_protocol_logs_and_failure_recovery(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "skill_retrieval"
            package.mkdir()
            (package / "__init__.py").touch()
            (package / "api.py").write_text(textwrap.dedent("""
                import os
                print("library import")

                class SkillSearch:
                    @classmethod
                    def from_paths(cls, candidates, model_dir, revision, cache_dir):
                        assert candidates == "skills.jsonl" and model_dir == "local-tokenizer"
                        assert revision == "d128750597153bb5987e10b1c3493a34e5a4502a"
                        assert cache_dir is None
                        assert os.environ["HF_HUB_OFFLINE"] == "1"
                        assert os.environ["TRANSFORMERS_OFFLINE"] == "1"
                        os.write(1, b"index initialized\\n")
                        return cls()

                    def request(self, req):
                        print("library diagnostic")
                        if req["query"] == "fail":
                            raise RuntimeError("lookup failed")
                        return {"request_id": req["request_id"], "status": "ok",
                                "ranked_skill_ids": ["skill"], "effective_query": req["query"]}
            """), encoding="utf-8")
            lines = [
                json.dumps({"request_id": "1", "query": "fail", "method": "bm25", "top_k": 1}),
                "{broken JSON",
                json.dumps({"request_id": "2", "query": "查询 天气", "method": "bm25", "top_k": 1},
                           ensure_ascii=False),
            ]
            result = self.run_bridge(directory, "\n".join(lines) + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        ready, failed, malformed, success = map(json.loads, result.stdout.splitlines())
        self.assertEqual(ready, {"status": "ready"})
        self.assertEqual(failed, {"request_id": "1", "status": "error",
                                  "error": {"code": "retrieval_failed", "message": "lookup failed"}})
        self.assertEqual(malformed["status"], "error")
        self.assertEqual(malformed["error"]["code"], "invalid_request")
        self.assertEqual(success, {"request_id": "2", "status": "ok",
                                   "ranked_skill_ids": ["skill"], "effective_query": "查询 天气"})
        self.assertEqual(result.stderr.count("index initialized"), 1)
        self.assertEqual(result.stderr.count("library diagnostic"), 2)
        self.assertIn("library import", result.stderr)

    def test_initialization_error_is_printed_before_protocol_eof(self):
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory) / "skill_retrieval"
            package.mkdir()
            (package / "__init__.py").touch()
            (package / "api.py").write_text(textwrap.dedent("""
                import sys
                import time
                def delayed_hook(kind, value, tb):
                    time.sleep(1)
                    sys.__excepthook__(kind, value, tb)
                sys.excepthook = delayed_hook
                class SkillSearch:
                    @classmethod
                    def from_paths(cls, **kwargs):
                        raise RuntimeError("cache identity mismatch: startup-regression")
            """), encoding="utf-8")
            process = subprocess.Popen(
                [sys.executable, "-B", "-u", "-X", "utf8", "-c", BRIDGE.read_text(encoding="utf-8"),
                 "--retrieval-repo", directory, "--candidates", "unused", "--model-dir", "unused"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding="utf-8",
            )
            # Match Go's EOF -> abort behavior; the root cause must already be
            # in stderr before closing the protocol allows the caller to kill.
            try:
                self.assertEqual(process.stdout.readline(), "")
            finally:
                if process.poll() is None:
                    process.kill()
                _, error = process.communicate(timeout=5)
            self.assertIn("cache identity mismatch: startup-regression", error)

    def test_missing_selected_checkout_fails_before_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            # An unrelated importable copy must not substitute for the selected checkout.
            fallback = Path(directory) / "skill_retrieval"
            fallback.mkdir()
            (fallback / "__init__.py").touch()
            (fallback / "api.py").write_text("raise RuntimeError('WRONG COPY')", encoding="utf-8")
            result = self.run_bridge(Path(directory) / "missing", "", dict(os.environ, PYTHONPATH=directory))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("skill_retrieval", result.stderr)
        self.assertNotIn("WRONG COPY", result.stderr)


if __name__ == "__main__":
    unittest.main()
