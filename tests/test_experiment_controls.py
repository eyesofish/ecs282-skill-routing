import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from scripts.compare_elasticsearch import Elastic, ensure_index
from scripts.compare_rrf import FrozenRetriever
from skill_retrieval.core import PreparedQuery
from skill_retrieval.dense import file_hash


class ExperimentControlTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).resolve().parents[1] / "experiments/elasticsearch_bm25.json"
        self.config = json.loads(self.path.read_text())

    def test_frozen_rankings_reject_different_query_ids(self):
        frozen = FrozenRetriever([], None, [{"skill_id": "test", "rank": 1}], [1, 2])
        with self.assertRaises(ValueError):
            frozen._retrieve(PreparedQuery("other", [3, 4], {}, False), 1)

    def test_elasticsearch_partial_results_are_not_accepted(self):
        es = Elastic(self.config)
        for value in ({"timed_out": True, "_shards": {"failed": 0}},
                      {"timed_out": False, "_shards": {"failed": 1}}):
            with self.subTest(value=value), patch.object(es, "request", return_value=value):
                with self.assertRaises(RuntimeError):
                    es.search("final text", self.config)

    def test_index_reuse_refreshes_without_body_and_rejects_missing_rows(self):
        records = MagicMock()
        records.__len__.return_value = 79141
        controls = {"identity": {"candidate_sha256": "test-only"}}
        meta = {"candidate_sha256": "test-only", "record_count": 79141, "config_sha256": file_hash(self.path)}
        es = MagicMock(index="test-index")
        es.request.side_effect = [{"test-index": {"mappings": {"_meta": meta}}}, {}, {"count": 79140}]
        with self.assertRaises(ValueError):
            ensure_index(es, self.config, records, controls)
        self.assertEqual(es.request.call_args_list[1], call("POST", "/test-index/_refresh"))


if __name__ == "__main__":
    unittest.main()
