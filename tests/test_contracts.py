from __future__ import annotations

import json
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator


ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts" / "v1"


class ContractExamplesTest(unittest.TestCase):
    def test_all_examples_match_their_schemas(self) -> None:
        pairs = {
            "candidate.schema.json": "candidate.json",
            "case.schema.json": "case.json",
            "gold-label.schema.json": "gold-label.json",
            "prediction.schema.json": "prediction.json",
        }
        for schema_name, example_name in pairs.items():
            with self.subTest(schema=schema_name):
                schema = json.loads((CONTRACTS / schema_name).read_text("utf-8"))
                example = json.loads(
                    (CONTRACTS / "examples" / example_name).read_text("utf-8")
                )
                Draft202012Validator.check_schema(schema)
                Draft202012Validator(schema).validate(example)

    def test_prediction_contract_rejects_duplicate_ids(self) -> None:
        schema = json.loads(
            (CONTRACTS / "prediction.schema.json").read_text("utf-8")
        )
        example = json.loads(
            (CONTRACTS / "examples" / "prediction.json").read_text("utf-8")
        )
        example["ranked_skill_ids"] = ["same", "same"]
        errors = list(Draft202012Validator(schema).iter_errors(example))
        self.assertTrue(errors)


if __name__ == "__main__":
    unittest.main()
