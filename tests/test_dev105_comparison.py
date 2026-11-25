import csv
import json
from pathlib import Path
import tempfile
import unittest

from scripts.integration.dev105_comparison import write_comparison
from scripts.integration.run_deepseek_smoke import write_rows
from src.analysis.analyze_runs import STRATEGY_ORDER
from src.evaluation.metrics import METRIC_NAMES


class PairedEvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.cases = self.out / "cases.jsonl"
        self.rows = [dict(case_id="a", task_id="t", condition_id="no-history", current_request="请求", history=[]),
                     dict(case_id="b", task_id="t", condition_id="related-500", current_request="请求",
                          history=[dict(role="user", content="历史")])]
        write_rows(self.cases, self.rows)
        for strategy in STRATEGY_ORDER:
            root = self.out / strategy
            folder = root / "runner"
            folder.mkdir(parents=True)
            predictions, audits, scores = [], [], []
            for index, row in enumerate(self.rows):
                key = row["case_id"]
                ids = [f"id-{i}" for i in range(20)]
                audit = dict(case_id=key, effective_query="请求", query_tokens_before=6,
                             query_tokens_after=6, truncated=False)
                if strategy == "fixed_window":
                    query = "请求" if not index else "请求\nuser: 历史"
                    audit["window"] = dict(assembled_query=query, current_tokens_before=6,
                                           history_messages_total=index, history_messages_kept=index,
                                           partial_oldest=False, history_clipped=False)
                    if index:
                        ids[0], ids[1] = ids[1], ids[0]
                        audit.update(effective_query="请求 user: 历史", query_tokens_before=10, query_tokens_after=10)
                if strategy == "query_rewriting":
                    ids[0], ids[2] = ids[2], ids[0]
                    audit["rewrite"] = dict(query="search", latency_ms=10.5,
                                            usage=dict(prompt_tokens=8, completion_tokens=2, total_tokens=10))
                predictions.append(dict(case_id=key, ranked_skill_ids=ids))
                audits.append(audit)
                scores.append(dict(case_id=key, status="success", metrics=dict.fromkeys(METRIC_NAMES, 0.5)))
            write_rows(folder / "predictions.jsonl", reversed(predictions))
            write_rows(folder / "query-audit.jsonl", audits)
            (root / "evaluation.json").write_text(json.dumps(dict(complete=True, per_case=scores,
                run=dict(run_id=strategy, strategy=strategy, method="bm25"))), encoding="utf-8")

    def test_pair_by_id_and_account_for_original_api_calls(self):
        result = write_comparison(self.out, self.cases)
        self.assertEqual(result["paired_cases"], 2)
        self.assertEqual(result["no_history_matching_queries_and_top20"], 1)
        self.assertEqual(result["original_rewrite_usage"],
                         dict(prompt_tokens=16, completion_tokens=4, total_tokens=20, latency_ms=21))
        self.assertEqual(result["examples"]["three_distinct_top1"]["case_id"], "b")
        with (self.out / "paired.csv").open(encoding="utf-8", newline="") as stream:
            a, b = csv.DictReader(stream)
        self.assertEqual(a["case_id"], "a")
        self.assertEqual(a["query_only_vs_fixed_window_first_difference"], "")
        self.assertEqual(b["query_only_vs_fixed_window_first_difference"], "1")
        self.assertEqual(b["query_only_vs_fixed_window_overlap"], "20")
        self.assertEqual(b["query_rewriting_MRR@20"], "0.5")

    def test_detect_empty_history_rank_mismatch_and_text_mismatch(self):
        path = self.out / "fixed_window/runner/predictions.jsonl"
        rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
        rows[1]["ranked_skill_ids"].reverse()
        path.unlink()
        write_rows(path, rows)
        with self.assertRaisesRegex(ValueError, "ordered top 20"):
            write_comparison(self.out, self.cases)
        rows[1]["ranked_skill_ids"].reverse()
        path.unlink()
        write_rows(path, rows)
        path = self.out / "fixed_window/runner/query-audit.jsonl"
        rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
        rows[0]["effective_query"] = "changed"
        path.unlink()
        write_rows(path, rows)
        with self.assertRaisesRegex(ValueError, "current-only text"):
            write_comparison(self.out, self.cases)

    def test_duplicate_audit_fails_comparison(self):
        path = self.out / "query_rewriting/runner/query-audit.jsonl"
        first = path.read_text(encoding="utf-8").splitlines()[0]
        with path.open("a", encoding="utf-8") as stream:
            print(first, file=stream)
        with self.assertRaisesRegex(ValueError, "duplicate case"):
            write_comparison(self.out, self.cases)

    def test_unrelated_text_cannot_pass_as_retained_history(self):
        path = self.out / "fixed_window/runner/query-audit.jsonl"
        rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]
        rows[1]["window"]["assembled_query"] = "请求\nuser: 错误"
        path.unlink()
        write_rows(path, rows)
        with self.assertRaisesRegex(ValueError, "source history tail"):
            write_comparison(self.out, self.cases)
