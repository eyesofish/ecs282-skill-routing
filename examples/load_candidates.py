#!/usr/bin/env python3
"""Minimal example for Person B: load the canonical candidate library."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Iterator


def iter_candidates(path: str | Path) -> Iterator[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            if not isinstance(record, dict) or not record.get("skill_id"):
                raise ValueError(f"invalid candidate at line {line_number}")
            yield record


def load_candidates(path: str | Path) -> list[dict[str, str]]:
    """Load all candidates for indexing; use iter_candidates for streaming."""
    return list(iter_candidates(path))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    first = None
    count = 0
    for item in iter_candidates("data/processed/candidates.jsonl"):
        first = first or item
        count += 1
    print(f"loaded {count} candidates")
    preview = dict(first or {})
    if len(preview.get("body", "")) > 240:
        preview["body"] = preview["body"][:240] + "..."
    print(json.dumps(preview, ensure_ascii=False, indent=2))
