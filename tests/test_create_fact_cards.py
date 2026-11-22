"""Tests for request-only fact cards."""

from __future__ import annotations

import unittest

from scripts.data.create_fact_cards import (
    FactCardError,
    build_fact_card,
    extract_facts,
    fact_is_grounded,
    validate_fact_cards,
)


REQUEST = """You need to calculate the mass of a 3D printed part. The input (`/root/scan.stl`) is a **binary STL**.

You need to:
1. Parse the binary STL and identify the largest connected component.
2. Save the result to `/root/mass_report.json` in the following format:

```json
{"main_part_mass": 12345.67, "material_id": 42}
```
"""


class FactCardTest(unittest.TestCase):
    def test_extracts_prose_and_skips_code(self) -> None:
        facts = extract_facts(REQUEST)
        self.assertIn("You need to calculate the mass of a 3D printed part.", facts)
        self.assertIn("Parse the binary STL and identify the largest connected component.", facts)
        self.assertFalse(any("main_part_mass" in fact for fact in facts))

    def test_every_fact_is_grounded_in_its_request(self) -> None:
        card = build_fact_card("t", "dev", REQUEST)
        self.assertTrue(all(fact_is_grounded(fact, REQUEST) for fact in card["facts"]))
        self.assertFalse(fact_is_grounded("Use the hidden skill library", REQUEST))

    def test_keeps_dunder_names_and_file_context(self) -> None:
        """Regression (v3.1 review): __init__ became init; lines lost their file."""
        request = (
            "Implement the controller described below.\n\n"
            "acc_system.py:\n"
            "Constructor: __init__(self, config) where config is a nested dict\n"
            "Methods: reset(), compute(error, dt) returns float\n\n"
            "Write all results into a single report file please.\n"
        )
        facts = extract_facts(request)
        self.assertIn(
            "acc_system.py: Constructor: __init__(self, config) where config is a nested dict",
            facts,
        )
        self.assertIn("acc_system.py: Methods: reset(), compute(error, dt) returns float", facts)
        # The blank line ends the file section.
        self.assertIn("Write all results into a single report file please.", facts)
        self.assertTrue(all(fact_is_grounded(fact, request) for fact in facts))

    def test_validation_rejects_invented_fact_and_missing_card(self) -> None:
        base = [{"task_id": "t", "current_request": REQUEST}]
        good = build_fact_card("t", "dev", REQUEST)
        validate_fact_cards([good], base)
        bad = dict(good, facts=["Use the hidden skill library", good["facts"][0]])
        with self.assertRaises(FactCardError):
            validate_fact_cards([bad], base)
        with self.assertRaises(FactCardError):
            validate_fact_cards([], base)


if __name__ == "__main__":
    unittest.main()
