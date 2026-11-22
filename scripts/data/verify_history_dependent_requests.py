#!/usr/bin/env python3
"""Verify the 20 history-dependent diagnostic requests.

Each record rewrites the final request of one test task so that explicit
details (domain, operation, tool, key files) are replaced by references to
earlier turns. The removed details are listed exactly as they appear in the
original request; every nonempty history for this record must later contain
them. Gold labels are unchanged and are not stored here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REQUESTS = ROOT / "data/stage2/history_dependent_requests.jsonl"
DEFAULT_POLICY = ROOT / "data/config/history_dependent_selection.json"
DEFAULT_BASE = ROOT / "data/stage2/test_no_history_cases.jsonl"
DEFAULT_SPLIT = ROOT / "data/splits/dev_test_split.json"
DEFAULT_GOLD = ROOT / "data/stage2/test_gold.jsonl"

RECORD_KEYS = {
    "schema_version",
    "dependent_id",
    "task_id",
    "split",
    "dependent_request",
    "removed_details",
    "blocked_terms",
    "review",
}
REVIEW_STATUSES = {"pending", "accepted", "revised", "rejected"}
MAX_DEPENDENT_WORDS = 80
# A dependent request must point back to earlier turns.
REFERENCE = re.compile(
    r"\b(earlier|before|as before|the same|same|we discussed|we went over|we talked about|"
    r"I (mentioned|described|gave you|listed|named|pointed you to|showed you|told you|shared|asked for|said))\b",
    re.IGNORECASE,
)


class DependentRequestError(ValueError):
    """Raised when the dependent-request artifact violates a rule."""


def read_jsonl(path: Path) -> list[dict]:
    records = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            value = json.loads(line)
            if not isinstance(value, dict):
                raise DependentRequestError(f"expected object at {path}:{line_number}")
            records.append(value)
    return records


def normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def contains_term(text: str, term: str) -> bool:
    """Case-insensitive whole-word (or whole-phrase) match."""
    pattern = r"(?<![\w-])" + re.escape(term) + r"(?![\w-])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def select_tasks(base_cases: list[dict], test_ids: set[str], policy: dict) -> list[str]:
    eligible = [
        case["task_id"]
        for case in base_cases
        if case["task_id"] in test_ids
        and len(case["current_request"].split()) <= policy["max_request_words"]
    ]
    key = policy["order_key"]
    eligible.sort(key=lambda task_id: hashlib.sha256(f"{key}{task_id}".encode("utf-8")).hexdigest())
    return eligible[: policy["count"]]


def gold_name_terms(gold_records: list[dict]) -> dict[str, set[str]]:
    """Skill IDs and their readable slugs for every relevant skill of a task."""
    terms: dict[str, set[str]] = {}
    for record in gold_records:
        ids = set(record.get("core_gt_ids", []))
        relevance = record.get("relevance", {})
        if isinstance(relevance, dict):
            ids.update(relevance)
        names = set()
        for skill_id in ids:
            names.add(skill_id)
            slug = skill_id.rsplit("/", 1)[-1]
            if len(slug) >= 6:
                names.add(slug)
                names.add(slug.replace("-", " "))
        terms[record["task_id"]] = names
    return terms


def validate_records(
    records: list[dict],
    *,
    originals: dict[str, str],
    expected_task_ids: list[str],
    test_ids: set[str],
    gold_terms: dict[str, set[str]],
) -> dict:
    if len(records) != len(expected_task_ids):
        raise DependentRequestError(f"expected {len(expected_task_ids)} records, found {len(records)}")
    task_ids = [record.get("task_id") for record in records]
    if task_ids != sorted(task_ids):
        raise DependentRequestError("records must be sorted by task_id")
    if len(set(task_ids)) != len(task_ids):
        raise DependentRequestError("duplicate task_id")
    if set(task_ids) != set(expected_task_ids):
        missing = sorted(set(expected_task_ids) - set(task_ids))
        extra = sorted(set(task_ids) - set(expected_task_ids))
        raise DependentRequestError(f"task selection differs from policy: missing {missing}, extra {extra}")

    statuses: dict[str, int] = {}
    removed_counts = []
    word_counts = []
    for record in records:
        task_id = record["task_id"]
        where = f"{task_id}:"
        if set(record) != RECORD_KEYS:
            raise DependentRequestError(f"{where} fields must be exactly {sorted(RECORD_KEYS)}")
        if record["schema_version"] != "1.0":
            raise DependentRequestError(f"{where} schema_version must be 1.0")
        if record["dependent_id"] != f"{task_id}__dependent__v1":
            raise DependentRequestError(f"{where} dependent_id must be {task_id}__dependent__v1")
        if record["split"] != "test" or task_id not in test_ids:
            raise DependentRequestError(f"{where} must be a test task")

        original = originals[task_id]
        request = record["dependent_request"]
        if not isinstance(request, str) or not request.strip():
            raise DependentRequestError(f"{where} dependent_request is empty")
        words = len(request.split())
        if words > MAX_DEPENDENT_WORDS:
            raise DependentRequestError(f"{where} dependent_request has {words} words (max {MAX_DEPENDENT_WORDS})")
        if words >= len(original.split()):
            raise DependentRequestError(f"{where} dependent_request is not shorter than the original")
        if normalize(request) == normalize(original):
            raise DependentRequestError(f"{where} dependent_request equals the original")
        if not REFERENCE.search(request):
            raise DependentRequestError(f"{where} dependent_request has no reference to earlier turns")

        removed = record["removed_details"]
        if not isinstance(removed, list) or not removed:
            raise DependentRequestError(f"{where} removed_details must be a nonempty list")
        if len(set(removed)) != len(removed):
            raise DependentRequestError(f"{where} duplicate removed detail")
        for detail in removed:
            if not isinstance(detail, str) or len(detail.strip()) < 3:
                raise DependentRequestError(f"{where} invalid removed detail {detail!r}")
            if detail not in original:
                raise DependentRequestError(f"{where} removed detail not copied exactly from the original: {detail!r}")
            if normalize(detail) in normalize(request):
                raise DependentRequestError(f"{where} removed detail still present: {detail!r}")

        blocked = record["blocked_terms"]
        if not isinstance(blocked, list) or not blocked:
            raise DependentRequestError(f"{where} blocked_terms must be a nonempty list")
        for term in blocked:
            if not isinstance(term, str) or not term.strip():
                raise DependentRequestError(f"{where} invalid blocked term {term!r}")
            if contains_term(request, term):
                raise DependentRequestError(f"{where} blocked term present in dependent_request: {term!r}")
        if not any(contains_term(original, term) for term in blocked):
            raise DependentRequestError(f"{where} no blocked term occurs in the original request")

        for name in gold_terms.get(task_id, set()):
            if name.casefold() in request.casefold():
                raise DependentRequestError(f"{where} dependent_request names a gold skill: {name!r}")

        review = record["review"]
        if not isinstance(review, dict) or set(review) != {"status", "reviewer", "notes"}:
            raise DependentRequestError(f"{where} review must have status, reviewer, notes")
        if review["status"] not in REVIEW_STATUSES:
            raise DependentRequestError(f"{where} review.status must be one of {sorted(REVIEW_STATUSES)}")
        statuses[review["status"]] = statuses.get(review["status"], 0) + 1
        removed_counts.append(len(removed))
        word_counts.append(words)

    return {
        "records": len(records),
        "review_status": dict(sorted(statuses.items())),
        "removed_details_per_record": {"min": min(removed_counts), "max": max(removed_counts)},
        "dependent_request_words": {"min": min(word_counts), "max": max(word_counts)},
    }


def write_review_sheet(path: Path, records: list[dict], originals: dict[str, str]) -> None:
    lines = [
        "# Review Sheet: 20 History-Dependent Requests",
        "",
        "Generated by `scripts/data/verify_history_dependent_requests.py --review-sheet`.",
        "Do not edit by hand; edit `data/stage2/history_dependent_requests.jsonl` and regenerate.",
        "",
        "For each record check: (1) the dependent request alone does not say which skill is needed;",
        "(2) the dependent request plus the removed details gives back the original task with no change",
        "and no new requirement; (3) it reads like a natural follow-up message. Then set",
        "`review.status` to `accepted`, `revised`, or `rejected` in the JSONL file.",
        "",
    ]
    for number, record in enumerate(records, start=1):
        lines += [
            f"## {number}. `{record['task_id']}` (status: {record['review']['status']})",
            "",
            "**Dependent request**",
            "",
            "> " + record["dependent_request"],
            "",
            "**Removed details (must appear in every nonempty history)**",
            "",
            *[f"- `{detail}`" if "`" not in detail else f"- {detail}" for detail in record["removed_details"]],
            "",
            "**Blocked terms:** " + ", ".join(record["blocked_terms"]),
            "",
            "<details><summary>Original request</summary>",
            "",
            "```text",
            originals[record["task_id"]].replace("```", "'''"),
            "```",
            "",
            "</details>",
            "",
        ]
    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--requests", type=Path, default=DEFAULT_REQUESTS)
    parser.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    parser.add_argument("--base-cases", type=Path, default=DEFAULT_BASE)
    parser.add_argument("--split", type=Path, default=DEFAULT_SPLIT)
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD)
    parser.add_argument("--review-sheet", type=Path, help="write a Markdown review sheet")
    parser.add_argument(
        "--require-reviewed",
        action="store_true",
        help="fail unless every record is accepted or revised",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        policy = json.loads(args.policy.read_text(encoding="utf-8"))
        split = json.loads(args.split.read_text(encoding="utf-8"))
        test_ids = set(split["test_task_ids"])
        base_cases = read_jsonl(args.base_cases)
        originals = {case["task_id"]: case["current_request"] for case in base_cases}
        expected = select_tasks(base_cases, test_ids, policy)
        records = read_jsonl(args.requests)
        summary = validate_records(
            records,
            originals=originals,
            expected_task_ids=expected,
            test_ids=test_ids,
            gold_terms=gold_name_terms(read_jsonl(args.gold)),
        )
        if args.require_reviewed:
            open_items = [r["task_id"] for r in records if r["review"]["status"] not in {"accepted", "revised"}]
            if open_items:
                raise DependentRequestError(f"not reviewed or rejected: {open_items}")
        if args.review_sheet:
            write_review_sheet(args.review_sheet, records, originals)
            print(f"wrote review sheet: {args.review_sheet}")
    except (OSError, KeyError, json.JSONDecodeError, DependentRequestError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print("history-dependent request verification passed")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
