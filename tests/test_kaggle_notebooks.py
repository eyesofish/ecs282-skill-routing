"""Run the Kaggle smoke notebook's control flow without a GPU or model.

The generator subprocess is replaced by a fake that exits with an error, so
these tests check only what the notebook does after a failed run.
"""

from __future__ import annotations

import contextlib
import io
import json
import pathlib
import tempfile
import types
import unittest
from pathlib import Path


NOTEBOOK = Path("notebooks/stage2_history_generation_kaggle.ipynb")


def cell_containing(marker: str) -> str:
    cells = json.loads(NOTEBOOK.read_text("utf-8"))["cells"]
    sources = ["".join(cell["source"]) for cell in cells if cell["cell_type"] == "code"]
    matches = [source for source in sources if marker in source]
    assert len(matches) == 1, marker
    return matches[0]


class FakeSubprocess:
    """Stands in for ``subprocess``: every command exits with ``returncode``."""

    def __init__(self, returncode: int, before_exit=None) -> None:
        self.returncode = returncode
        self.before_exit = before_exit
        self.commands: list[list[str]] = []

    def run(self, command, **_kwargs):
        self.commands.append(command)
        if self.before_exit:
            self.before_exit()
        return types.SimpleNamespace(returncode=self.returncode)


class SmokeNotebookTest(unittest.TestCase):
    def run_smoke_cells(self, output: Path, fake: FakeSubprocess) -> tuple[dict, str]:
        namespace = {
            "json": json, "pathlib": pathlib, "sys": types.SimpleNamespace(executable="python"),
            "subprocess": fake, "OUTPUT": output, "GPU_ENV": {},
        }
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            exec(cell_containing("SMOKE_OK = run_generation"), namespace)
            exec(cell_containing("PREFIX = 'smoke_v3'"), namespace)
        return namespace, printed.getvalue()

    def test_failure_before_any_checkpoint_does_not_stop_the_notebook(self) -> None:
        """PR #20 review: show_failed_drafts raised FileNotFoundError here."""
        with tempfile.TemporaryDirectory() as directory:
            fake = FakeSubprocess(returncode=1)
            namespace, printed = self.run_smoke_cells(Path(directory), fake)
        self.assertFalse(namespace["SMOKE_OK"])
        self.assertEqual(len(fake.commands), 1, "the verifier must not run after a failure")
        self.assertIn("exited with code 1", printed)
        self.assertIn("No checkpoint yet", printed)
        self.assertIn("Skipped: generation failed", printed)

    def test_failed_histories_show_their_last_rejected_drafts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)

            def write_partial_run() -> None:
                (output / "smoke_v3_checkpoint.jsonl").write_text(
                    json.dumps({"case_id": "a__related-500__v1", "status": "success"}) + "\n"
                    + json.dumps({"case_id": "a__related-2000__v1", "status": "error",
                                  "error": "user turn failed 4 times"}) + "\n",
                    encoding="utf-8",
                )
                (output / "smoke_v3_rejected_drafts.jsonl").write_text(
                    json.dumps({"case_id": "a__related-2000__v1", "history_attempt": 1,
                                "message_index": 6, "speaker": "user", "turn_attempt": 4,
                                "reasons": ["it copied wording"], "text": "Next, tune it."}) + "\n",
                    encoding="utf-8",
                )

            namespace, printed = self.run_smoke_cells(output, FakeSubprocess(2, write_partial_run))
        self.assertFalse(namespace["SMOKE_OK"])
        self.assertIn("a__related-2000__v1 | error: user turn failed 4 times", printed)
        self.assertIn("Next, tune it.", printed)
        self.assertNotIn("a__related-500__v1 | error", printed)


if __name__ == "__main__":
    unittest.main()
