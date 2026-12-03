import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from scripts.compare_elasticsearch import Elastic, ensure_index, main
from scripts.compare_rrf import FrozenRetriever, read_controls, write_controls
from skill_retrieval.core import PreparedQuery
from skill_retrieval.dense import file_hash


class ExperimentControlTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__).resolve().parents[1] / "experiments/elasticsearch_bm25.json"
        self.config = json.loads(self.path.read_text())

    def test_controls_round_trip_unicode_with_stable_utf8_bytes(self):
        controls = {"cases": [{"query": "resolution ≤ 2 Å"}]}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "controls.json"
            write_controls(path, controls)
            expected = json.dumps(controls, ensure_ascii=False, indent=2) + "\n"
            self.assertEqual(path.read_bytes(), expected.encode("utf-8"))
            self.assertEqual(read_controls(path), controls)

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

    def test_foreign_node_is_rejected_before_index_requests(self):
        for version, cluster in ((self.config["elasticsearch_version"], "another-cluster"),
                                 ("0.0.0", "skill-routing-experiment")):
            server = {"version": {"number": version}, "cluster_name": cluster}
            with self.subTest(server=server), patch.object(Elastic, "request", return_value=server) as request:
                with self.assertRaisesRegex(ValueError, "version or cluster"):
                    main()
                request.assert_called_once_with("GET", "/")

    def test_index_reuse_refuses_different_identity_without_writes(self):
        es = MagicMock(index="test-index")
        es.request.return_value = {"test-index": {"mappings": {"_meta": {"candidate_sha256": "foreign"}}}}
        with self.assertRaisesRegex(ValueError, "different identity"):
            ensure_index(es, self.config, [], {"identity": {"candidate_sha256": "expected"}})
        es.request.assert_called_once_with("GET", "/test-index")

    def test_interrupted_index_replays_stable_ids_then_reuses_complete_index(self):
        records = [{"skill_id": str(i), "name": "name", "description": "description"} for i in range(501)]
        controls = {"identity": {"candidate_sha256": "test-only"}}
        meta = {"candidate_sha256": "test-only", "record_count": len(records), "config_sha256": file_hash(self.path)}
        existing = {"test-index": {"mappings": {"_meta": meta}}}
        es = MagicMock(index="test-index")
        missing = urllib.error.HTTPError("test-index", 404, "not found", {}, None)
        failed_batch = {"errors": True, "items": [{"create": {"status": 429, "error": {"type": "rejected"}}}]}
        es.request.side_effect = [missing, {}, {"errors": False}, failed_batch]
        with self.assertRaisesRegex(RuntimeError, "bulk indexing failed"):
            ensure_index(es, self.config, records, controls)
        initial_batches = es.request.call_args_list[2:]
        ids = [json.loads(action)["create"]["_id"] for batch in initial_batches
               for action in batch.kwargs["ndjson"].splitlines()[::2]]
        self.assertEqual(ids, [str(i) for i in range(len(records))])

        refresh_count = [call("POST", "/test-index/_refresh"), call("GET", "/test-index/_count")]
        conflict = {"create": {"status": 409, "error": {"type": "version_conflict_engine_exception"}}}
        duplicate_batch = {"errors": True, "items": [conflict] * 500}
        for final_count in (500, 501):
            es.reset_mock()
            es.request.side_effect = [existing, {}, {"count": 500}, duplicate_batch, {"errors": False},
                                      {}, {"count": final_count}]
            with self.subTest(final_count=final_count):
                if final_count == 500:
                    with self.assertRaisesRegex(ValueError, "count mismatch"):
                        ensure_index(es, self.config, records, controls)
                else:
                    self.assertEqual(ensure_index(es, self.config, records, controls), meta)
                self.assertEqual(es.request.call_args_list, [call("GET", "/test-index")] + refresh_count
                                 + initial_batches + refresh_count)

        es.reset_mock()
        es.request.side_effect = [existing, {}, {"count": len(records)}]
        self.assertEqual(ensure_index(es, self.config, records, controls), meta)
        self.assertEqual(es.request.call_args_list, [call("GET", "/test-index")] + refresh_count)


if __name__ == "__main__":
    unittest.main()
