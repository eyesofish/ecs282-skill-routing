import re
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace


BRIDGE = Path(__file__).resolve().parents[1] / "internal" / "runner" / "bm25_bridge.py"
dispatch = runpy.run_path(str(BRIDGE))["dispatch"]


class TestSearch:
    """One token per non-whitespace code point, plus prefix and two special tokens."""

    __test__ = False

    def __init__(self):
        self.policy = SimpleNamespace(tokenizer=self.tokenizer)
        self.last_request = None

    def tokenizer(self, text, *, add_special_tokens, return_offsets_mapping):
        assert not add_special_tokens and return_offsets_mapping
        return {"offset_mapping": [m.span() for m in re.finditer(r"\S", text)]}

    def prepare_query(self, text):
        before = len(re.findall(r"\S", "query: " + text)) + 2
        # Use a different effective value so an incorrect use of the normalized
        # form for the next B query breaks empty-history and Unicode tests.
        effective = "".join(re.findall(r"\S", text)[:248]).casefold()
        return {"effective_query": effective, "query_tokens_before": before,
                "query_tokens_after": min(before, 256), "truncated": before > 256}

    def request(self, request):
        self.last_request = request
        prepared = self.prepare_query(request["query"])
        return {"request_id": request["request_id"], "status": "ok",
                "ranked_skill_ids": ["id:" + prepared["effective_query"]], **prepared}


class FixedWindowBridgeTest(unittest.TestCase):
    def setUp(self):
        self.search = TestSearch()

    def retrieve(self, current, history):
        return dispatch(self.search, {"request_id": "1", "method": "bm25", "top_k": 20,
                                      "query": current, "strategy": "fixed_window", "history": history})

    def test_empty_history_matches_direct_query_and_ids_even_for_long_current(self):
        for current in ("请求  ≤  É", "好" * 300):
            with self.subTest(current=current[:4]):
                ordinary = {"request_id": "1", "method": "bm25", "top_k": 20, "query": current}
                fixed = self.retrieve(current, [])
                self.assertEqual(self.search.last_request, ordinary)
                window = fixed.pop("window")
                self.assertEqual(window, {"assembled_query": current,
                                          "current_tokens_before": fixed["query_tokens_before"],
                                          "history_messages_total": 0, "history_messages_kept": 0,
                                          "history_clipped": False, "partial_oldest": False})
                self.assertEqual(fixed, dispatch(self.search, ordinary))

    def test_full_messages_keep_roles_and_oldest_first_order_after_current(self):
        history = [{"role": "user", "content": "E\u0301 ≤ 零"},
                   {"role": "assistant", "content": "新🙂"}]
        fixed = self.retrieve("α", history)
        self.assertEqual(self.search.last_request["query"], "α\nuser: E\u0301 ≤ 零\nassistant: 新🙂")
        self.assertEqual(fixed["window"]["history_messages_kept"], 2)
        self.assertFalse(fixed["window"]["history_clipped"])
        self.assertFalse(fixed["truncated"])

    def test_single_long_message_keeps_recent_suffix_under_token_budget(self):
        history = [{"role": "user", "content": "旧" * 10000 + "最新🌿"}]
        result = self.retrieve("求", history)
        window = result["window"]
        self.assertEqual(window["assembled_query"], "求\nuser: " + "旧" * 239 + "最新🌿")
        self.assertTrue(window["partial_oldest"])
        self.assertTrue(window["history_clipped"])
        self.assertEqual(window["history_messages_kept"], 1)
        self.assertEqual(result["query_tokens_before"], 256)
        self.assertFalse(result["truncated"])

    def test_complete_newest_and_suffix_of_preceding_turn(self):
        history = [{"role": "user", "content": "discard completely"},
                   {"role": "assistant", "content": "x" * 1000 + "结尾"},
                   {"role": "user", "content": "最新"}]
        result = self.retrieve("A" * 225, history)
        self.assertEqual(result["window"]["assembled_query"],
                         "A" * 225 + "\nassistant: xxxx结尾\nuser: 最新")
        self.assertEqual(result["query_tokens_after"], 256)
        self.assertEqual(result["window"]["history_messages_kept"], 2)
        self.assertTrue(result["window"]["partial_oldest"])

    def test_exact_budget_overlong_current_and_unaffordable_role_label(self):
        # A blank line or a label with no content cannot use spare budget.
        for size in (246, 248, 249):
            with self.subTest(size=size):
                current = "X" * size
                result = self.retrieve(current, [{"role": "user", "content": "旧末"}])
                self.assertEqual(result["window"]["assembled_query"], current)
                self.assertTrue(result["window"]["history_clipped"])
                self.assertFalse(result["window"]["partial_oldest"])
                self.assertEqual(result["window"]["history_messages_kept"], 0)
                self.assertEqual(result["truncated"], size > 248)
                self.assertEqual(result["query_tokens_after"], min(size + 8, 256))

    def test_exactly_fitting_latest_message_omits_older_turn_whole(self):
        history = [{"role": "user", "content": "old"}, {"role": "assistant", "content": "Y"}]
        result = self.retrieve("X" * 237, history)
        window = result["window"]
        self.assertEqual(window["assembled_query"], "X" * 237 + "\nassistant: Y")
        self.assertEqual(result["query_tokens_before"], 256)
        self.assertEqual(window["history_messages_kept"], 1)
        self.assertTrue(window["history_clipped"])
        self.assertFalse(window["partial_oldest"])


if __name__ == "__main__":
    unittest.main()
