"""Tests for deterministic, stratified task-level splitting."""

from __future__ import annotations

import unittest

from scripts.data.create_dev_test_split import SplitError, create_split


class DevTestSplitTest(unittest.TestCase):
    def setUp(self) -> None:
        self.metadata = {
            "cs-1": {"stratum": "clean_single"},
            "cs-2": {"stratum": "clean_single"},
            "cm-1": {"stratum": "clean_multi"},
            "cm-2": {"stratum": "clean_multi"},
            "ms-1": {"stratum": "mixed_single"},
            "ms-2": {"stratum": "mixed_single"},
            "mm-1": {"stratum": "mixed_multi"},
            "mm-2": {"stratum": "mixed_multi"},
        }
        self.targets = {
            "clean_single": 1,
            "clean_multi": 1,
            "mixed_single": 1,
            "mixed_multi": 1,
        }

    def test_split_is_deterministic_and_keeps_mandatory_dev_task(self) -> None:
        first = create_split(self.metadata, ["cs-1"], self.targets, 282)
        second = create_split(self.metadata, ["cs-1"], self.targets, 282)
        self.assertEqual(first, second)
        dev, test = first
        self.assertIn("cs-1", dev)
        self.assertEqual(len(dev), 4)
        self.assertEqual(len(test), 4)
        self.assertFalse(set(dev) & set(test))
        self.assertEqual(set(dev) | set(test), set(self.metadata))

    def test_rejects_target_below_mandatory_count(self) -> None:
        targets = dict(self.targets)
        targets["clean_single"] = 0
        with self.assertRaisesRegex(SplitError, "below mandatory count"):
            create_split(self.metadata, ["cs-1"], targets, 282)


if __name__ == "__main__":
    unittest.main()
