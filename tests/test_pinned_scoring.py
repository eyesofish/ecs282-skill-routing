"""Keep historical scoring independent of the importable current evaluator."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest
from unittest.mock import patch

from scripts import run_stage1


class PinnedScoringTest(unittest.TestCase):
    def test_selected_snapshot_wins_over_current_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            current, snapshot = root / "current", root / "snapshot"
            for checkout, source in (
                (current, "raise SystemExit('WRONG CURRENT SCORER')\n"),
                (snapshot, textwrap.dedent("""
                    import argparse
                    import json
                    from pathlib import Path
                    parser = argparse.ArgumentParser()
                    for name in ('cases', 'gold', 'predictions', 'candidates', 'output'):
                        parser.add_argument('--' + name, type=Path, required=True)
                    args = parser.parse_args()
                    assert all(path.is_absolute() for path in vars(args).values())
                    contents = {name: path.read_text(encoding='utf-8')
                                for name, path in vars(args).items() if name != 'output'}
                    args.output.write_text(json.dumps({
                        'scorer': str(Path(__file__).resolve()),
                        'contents': contents,
                    }, ensure_ascii=False), encoding='utf-8')
                """)),
            ):
                package = checkout / "src/evaluation"
                package.mkdir(parents=True)
                (package.parent / "__init__.py").touch()
                (package / "__init__.py").touch()
                (package / "evaluate_predictions.py").write_text(source, encoding="utf-8")
            (current / ".cache/dataset").mkdir(parents=True)
            for name in ("cases.jsonl", "gold.jsonl", "predictions.jsonl", ".cache/dataset/candidates.jsonl"):
                (current / name).write_text('query ≤ 256\n', encoding="utf-8")
            previous = Path.cwd()
            try:
                os.chdir(current)
                with patch.object(run_stage1, "ROOT", current), patch.object(run_stage1, "A", snapshot), \
                        patch.dict(os.environ, {"PYTHONPATH": str(current)}):
                    report = run_stage1.score(Path("cases.jsonl"), Path("predictions.jsonl"),
                                              Path("gold.jsonl"), Path("evaluation.json"))
            finally:
                os.chdir(previous)
            self.assertEqual(report["scorer"], str(snapshot / "src/evaluation/evaluate_predictions.py"))
            self.assertEqual(set(report["contents"].values()), {'query ≤ 256\n'})
            self.assertTrue((current / "evaluation.json").exists())
            self.assertFalse((snapshot / "evaluation.json").exists())

    def test_snapshot_failure_is_propagated_without_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            snapshot = Path(directory)
            package = snapshot / "src/evaluation"
            package.mkdir(parents=True)
            (package.parent / "__init__.py").touch()
            (package / "__init__.py").touch()
            (package / "evaluate_predictions.py").write_text("raise SystemExit(23)\n", encoding="utf-8")
            with patch.object(run_stage1, "A", snapshot):
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    run_stage1.score(snapshot / "cases", snapshot / "predictions",
                                     snapshot / "gold", snapshot / "output")
            self.assertEqual(error.exception.returncode, 23)
            self.assertFalse((snapshot / "output").exists())


if __name__ == "__main__":
    unittest.main()
