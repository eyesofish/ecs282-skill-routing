"""Run the Kaggle smoke notebook's control flow without a GPU or model.

The generator subprocess is replaced by a fake that exits with an error, so
these tests check only what the notebook does after a failed run.
"""

from __future__ import annotations

import contextlib
import io
import json
import pathlib
import shutil
import zipfile
import tempfile
import types
import unittest
from pathlib import Path


NOTEBOOK = Path("notebooks/stage2_history_generation_kaggle.ipynb")
DEV15_NOTEBOOK = Path("notebooks/stage2_dev15_two_gpu_kaggle.ipynb")


def cell_containing(marker: str, notebook: Path = NOTEBOOK) -> str:
    cells = json.loads(notebook.read_text("utf-8"))["cells"]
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


class Dev15ResumeTest(unittest.TestCase):
    """The dev15 notebook continues an earlier run from uploaded checkpoints."""

    def run_settings_cell(self, input_root: Path, output: Path) -> tuple[dict, str]:
        namespace = {"pathlib": pathlib, "INPUT_ROOT": input_root, "OUTPUT": output}
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            exec(cell_containing("PREFIX = 'dev15_v35'", DEV15_NOTEBOOK), namespace)
        return namespace, printed.getvalue()

    def test_uploaded_checkpoints_seed_both_shards(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upload = root / "input" / "ecs282-dev15-v35-checkpoints"
            upload.mkdir(parents=True)
            for gpu in ("0", "1"):
                (upload / f"dev15_v35_gpu{gpu}_checkpoint.jsonl").write_text(
                    json.dumps({"case_id": f"task-{gpu}__related-500__v1"}) + "\n", encoding="utf-8"
                )
            (upload / "dev15_v34_gpu0_checkpoint.jsonl").write_text("{}\n", encoding="utf-8")
            output = root / "output"
            output.mkdir()
            namespace, _ = self.run_settings_cell(root / "input", output)
            self.assertEqual([Path(p).name for p in namespace["RESUME_FROM"]],
                             ["dev15_v35_gpu0_checkpoint.jsonl", "dev15_v35_gpu1_checkpoint.jsonl"])
            for gpu in ("0", "1"):
                seeded = (output / f"dev15_v35_gpu{gpu}_checkpoint.jsonl").read_text(encoding="utf-8")
                self.assertEqual(len(seeded.splitlines()), 2)

    def test_no_uploaded_checkpoints_starts_fresh(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input").mkdir()
            namespace, printed = self.run_settings_cell(root / "input", root)
        self.assertEqual(namespace["RESUME_FROM"], [])
        self.assertIn("fresh run", printed)


FORMAL_NOTEBOOK = Path("notebooks/stage2_formal_two_gpu_kaggle.ipynb")


class FormalNotebookTest(unittest.TestCase):
    """Session handling and merging of the formal two-GPU notebook."""

    def run_settings(self, input_root: Path, output: Path, session: int) -> tuple[dict, str]:
        source = cell_containing("SESSION = 1", FORMAL_NOTEBOOK).replace(
            "SESSION = 1", f"SESSION = {session}", 1)
        namespace = {"pathlib": pathlib, "INPUT_ROOT": input_root, "OUTPUT": output}
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            exec(source, namespace)
        return namespace, printed.getvalue()

    def test_parts_cover_all_tasks_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input").mkdir()
            namespace, _ = self.run_settings(root / "input", root, 1)
        parts = namespace["PARTS"]
        main = sorted(t for part in ("main-a", "main-b") for _, offset, limit in parts[part][1]
                      for t in range(offset, offset + limit))
        self.assertEqual(main, list(range(60)))
        dependent = sorted(t for _, offset, limit in parts["dependent"][1] for t in range(offset, offset + limit))
        self.assertEqual(dependent, list(range(20)))
        self.assertEqual(namespace["SESSIONS"],
                         {1: ["main-a"], 2: ["main-b", "dependent"], 3: ["dependent"]})
        self.assertEqual(namespace["RUN_PARTS"], ["main-a"])

    def test_session_two_reuses_uploaded_session_one_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upload = root / "input" / "formal-session1"
            upload.mkdir(parents=True)
            for gpu in ("0", "1"):
                (upload / f"formal_main-a_gpu{gpu}_checkpoint.jsonl").write_text(
                    json.dumps({"case_id": f"t{gpu}__related-500__v1"}) + "\n", encoding="utf-8")
            output = root / "output"
            output.mkdir()
            namespace, _ = self.run_settings(root / "input", output, 2)
            self.assertEqual(namespace["RUN_PARTS"], ["main-b", "dependent"])
            seeded = sorted(p.name for p in output.iterdir())
        self.assertEqual(seeded, ["formal_main-a_gpu0_checkpoint.jsonl", "formal_main-a_gpu1_checkpoint.jsonl"])

    def test_retry_survives_legacy_checkpoint_and_only_verified_sets_ship(self):
        from scripts.data.generate_histories import latest_checkpoint_records

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            uploads, output = root / "input", root / "output"
            uploads.mkdir()
            output.mkdir()
            tasks = sorted(json.loads(line)["task_id"] for line in Path(
                "data/stage2/test_no_history_cases.jsonl").read_text("utf-8").splitlines())
            def record(task, status):
                return json.dumps(dict(task_id=task, case_id=task + "__related-500__v1",
                                       status=status)) + "\n"

            stale = record(tasks[0], "error")
            for gpu in (0, 1):
                (uploads / f"formal_main-a_gpu{gpu}_checkpoint.jsonl").write_text(
                    stale + record(tasks[15], "success"))
            ns, _ = self.run_settings(uploads, output, 2)
            shard = ns["shard_checkpoint"]
            with shard("main-a", "0").open("a") as stream:
                stream.write(record(tasks[0], "success"))
            for part in ("main-b", "dependent"):
                for gpu in ("0", "1"):
                    shard(part, gpu).touch()

            def run(command, **kwargs):
                if "--output-cases" in command:
                    Path(command[command.index("--output-cases") + 1]).write_text("{}\n")
                failed = "--cases" in command and "--dependent-requests" in command
                return types.SimpleNamespace(returncode=int(failed))

            (output / "formal_dependent_cases.jsonl").write_text("old delivery")
            ns.update(json=json, hashlib=__import__("hashlib"), sys=__import__("sys"),
                      subprocess=types.SimpleNamespace(run=run), CONFIG_ID="test",
                      shutil=shutil, SESSION=2)
            exec(cell_containing("SETS = {", FORMAL_NOTEBOOK), ns)
            archive_cell = cell_containing("shutil.make_archive", FORMAL_NOTEBOOK)
            exec(archive_cell.replace("/kaggle/working/", root.as_posix() + "/"), ns)
            with self.subTest("delivery"), zipfile.ZipFile(ns["archive"]) as archive:
                self.assertIn("formal_main_cases.jsonl", archive.namelist())
                self.assertNotIn("formal_dependent_cases.jsonl", archive.namelist())
                self.assertIn("formal_dependent_checkpoint.jsonl", archive.namelist())
            records = latest_checkpoint_records(output / "formal_main_checkpoint.jsonl")
            self.assertEqual([r["status"] for r in records.values()], ["success", "success"])

    def test_merge_skips_incomplete_sets_and_verifies_dependent_cases_separately(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input").mkdir()
            output = root / "output"
            output.mkdir()
            namespace, _ = self.run_settings(root / "input", output, 2)
            for gpu in ("0", "1"):  # only the dependent part is available
                namespace["shard_checkpoint"]("dependent", gpu).touch()

            def write_cases() -> None:
                (output / "candidate_dependent.jsonl").write_text("{}\n" * 80, encoding="utf-8")
                (output / "formal_dependent_metadata.jsonl").write_text(
                    '{"quality_fallback": true}\n' + "{}\n" * 59, encoding="utf-8")

            fake = FakeSubprocess(0, write_cases)
            namespace.update({"json": json, "hashlib": __import__("hashlib"), "sys": types.SimpleNamespace(executable="python"),
                              "subprocess": fake, "CONFIG_ID": "history-generation-v3.5"})
            printed = io.StringIO()
            with contextlib.redirect_stdout(printed):
                exec(cell_containing("SETS = {", FORMAL_NOTEBOOK), namespace)
            manifest = json.loads((output / "formal_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("main: skipped", printed.getvalue())
        self.assertEqual(list(manifest["sets"]), ["dependent"])
        self.assertEqual(manifest["sets"]["dependent"]["cases"], 80)
        self.assertEqual(manifest["sets"]["dependent"]["quality_fallback_histories"], 1)
        self.assertEqual(len(fake.commands), 2)
        for command in fake.commands:  # materialize and verify both use the dependent requests
            self.assertIn("--dependent-requests", command)
        self.assertIn("20", fake.commands[1])
        self.assertIn("--quality-fallback", fake.commands[0])
        self.assertIn("--allow-quality-fallback", fake.commands[1])

    def run_generation_cell(self, namespace) -> list[list[str]]:
        launched = []

        class FakeProcess:
            pid = 1
            returncode = 0

            def poll(self):
                return 0

        def popen(command, **_kwargs):
            launched.append(command)
            return FakeProcess()

        namespace.update({"json": json, "os": __import__("os"), "time": __import__("time"),
                          "sys": types.SimpleNamespace(executable="python"),
                          "subprocess": types.SimpleNamespace(Popen=popen, STDOUT=-2)})
        with contextlib.redirect_stdout(io.StringIO()):
            exec(cell_containing("def run_round", FORMAL_NOTEBOOK), namespace)
        return launched

    def test_session_three_runs_only_the_dependent_fallback_round(self) -> None:
        """2026-11-26: session 2 left most dependent histories failed."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upload = root / "input" / "formal-session2"
            upload.mkdir(parents=True)
            for gpu in ("0", "1"):
                (upload / f"formal_dependent_gpu{gpu}_checkpoint.jsonl").write_text(
                    json.dumps({"case_id": f"t{gpu}__dependent-related-500__v1", "status": "error"}) + "\n",
                    encoding="utf-8")
            output = root / "output"
            output.mkdir()
            namespace, _ = self.run_settings(root / "input", output, 3)
            self.assertEqual(namespace["RUN_PARTS"], ["dependent"])
            self.assertEqual(namespace["MAX_ROUNDS"], 0)
            launched = self.run_generation_cell(namespace)
        self.assertEqual(len(launched), 2)
        for command in launched:
            self.assertIn("--quality-fallback", command)
            self.assertIn("--dependent-requests", command)
            self.assertIn("--retry-errors", command)

    def test_session_three_without_uploaded_checkpoints_stops_early(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "input").mkdir()
            with self.assertRaisesRegex(AssertionError, "Session 3 needs"):
                self.run_settings(root / "input", root, 3)

    def test_session_two_runs_a_quality_fallback_round_for_session_one_failures(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            upload = root / "input" / "formal-session1"
            upload.mkdir(parents=True)
            records = {"0": [{"case_id": "x__related-500__v1", "status": "error"},
                             {"case_id": "x__related-500__v1", "status": "success"}],
                       "1": [{"case_id": "y__related-500__v1", "status": "error"}]}
            for gpu, rows in records.items():
                (upload / f"formal_main-a_gpu{gpu}_checkpoint.jsonl").write_text(
                    "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            output = root / "output"
            output.mkdir()
            namespace, _ = self.run_settings(root / "input", output, 2)
            launched = []

            class FakeProcess:
                pid = 1
                returncode = 0

                def poll(self):
                    return 0

            def popen(command, **_kwargs):
                launched.append(command)
                return FakeProcess()

            namespace.update({"json": json, "os": __import__("os"), "time": __import__("time"),
                              "sys": types.SimpleNamespace(executable="python"),
                              "subprocess": types.SimpleNamespace(Popen=popen, STDOUT=-2)})
            with contextlib.redirect_stdout(io.StringIO()):
                exec(cell_containing("def run_round", FORMAL_NOTEBOOK), namespace)
        fallback = [c for c in launched if "--quality-fallback" in c]
        normal = [c for c in launched if "--quality-fallback" not in c]
        # Normal rounds only for this session's parts; the fallback round only
        # for the main-a shard that still has a failure (GPU 1).
        self.assertTrue(normal)
        self.assertFalse(any("formal_main-a" in " ".join(c) for c in normal))
        self.assertEqual([c[c.index("--checkpoint") + 1] for c in fallback],
                         [str(output / "formal_main-a_gpu1_checkpoint.jsonl")])


if __name__ == "__main__":
    unittest.main()
