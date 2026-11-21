import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import report_elasticsearch_comparison as report


class ReportVerificationTests(unittest.TestCase):
    def test_report_checks_each_result_and_its_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for path in (".cache/issue6", ".cache/issue7", "reports/person_b", "docs"):
                (root / path).mkdir(parents=True)
            for issue in ("issue6", "issue7"):
                data = json.loads((report.ROOT / f"reports/person_b/{issue}.json").read_bytes())
                data["selected_analyses"] = []
                (root / f".cache/{issue}/summary.json").write_text(json.dumps(data), encoding="utf-8")
            baseline = {"bm25": {"cases": 15, report.BASELINE_FLAG: True},
                        "e5": {"cases": 15, report.BASELINE_FLAG: False},
                        "rrf": {"cases": 14, report.BASELINE_FLAG: True}}
            (root / ".cache/issue6/baseline-ranking-verification.json").write_text(json.dumps(baseline), encoding="utf-8")
            restart_path = root / ".cache/issue7/restart-verification.json"
            with patch.object(report, "ROOT", root):
                for restart, status in (
                    (None, "未核验"),
                    ({report.RESTART_FLAG: False}, "不一致"),
                    ({report.RESTART_FLAG: True, "index_count": 79141}, "未核验"),
                    ({report.RESTART_FLAG: True, "cases": 15}, "通过"),
                ):
                    with self.subTest(restart=restart):
                        if restart is not None:
                            restart_path.write_text(json.dumps(restart), encoding="utf-8")
                        report.main()
                        markdown = (root / "docs/issue7-elasticsearch-comparison.md").read_text(encoding="utf-8")
                        self.assertIn("BM25 基线 top20 通过（已比较 15/15 题）", markdown)
                        self.assertIn("E5 基线 top20 不一致", markdown)
                        self.assertIn("RRF 基线 top20 未核验（已比较 14/15 题）", markdown)
                        self.assertIn("ES 重启前后 top100 排名和分数 " + status, markdown)

    def test_restart_counts_distinct_full_rankings_and_rejects_stale_evidence(self):
        case_ids = {str(i) for i in range(15)}
        hits = [{"rank": i, "skill_id": str(i), "score": 1 / i} for i in range(1, 101)]
        rows = [{"case_id": case_id, "hits": hits} for case_id in sorted(case_ids)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before, after = root / "before.json", root / "es-rankings.json"
            before.write_text(json.dumps(rows), encoding="utf-8")
            after.write_text(json.dumps(rows[::-1]), encoding="utf-8")
            result = report.restart_verification(root, before, case_ids)
            self.assertIs(result[report.RESTART_FLAG], True)
            self.assertEqual(result["cases"], 15)
            self.assertEqual(report.restart_verification(root, None, case_ids), result)

            after.write_text(json.dumps(rows[:-1]), encoding="utf-8")
            self.assertIsNone(report.restart_verification(root, None, case_ids))
            partial = report.restart_verification(root, before, case_ids)
            self.assertEqual(partial["cases"], 14)
            self.assertIsNone(partial[report.RESTART_FLAG])

            rows[-1]["hits"] = hits[:99]
            after.write_text(json.dumps(rows), encoding="utf-8")
            mismatch = report.restart_verification(root, before, case_ids)
            self.assertEqual(mismatch["cases"], 15)
            self.assertIs(mismatch[report.RESTART_FLAG], False)

            rows[-1]["hits"] = hits
            rows[0]["hits"] = [dict(hits[0], score=2), *hits[1:]]
            after.write_text(json.dumps(rows), encoding="utf-8")
            mismatch = report.restart_verification(root, before, case_ids)
            self.assertIs(mismatch[report.RESTART_FLAG], False)

            after.write_text(json.dumps([rows[0]] * 15), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                report.restart_verification(root, before, case_ids)
