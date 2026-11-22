"""Generate independent BM25 rankings from B's public Python interface."""

import argparse
import json
import os
import sys
from pathlib import Path

if __package__:
    from .dev15_inputs import TOKENIZER_REVISION
else:
    from dev15_inputs import TOKENIZER_REVISION


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("retrieval-repo", "model-dir", "candidates", "cases", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()

    repo = args.retrieval_repo.resolve()
    package = repo / "skill_retrieval"
    if not all((package / name).is_file() for name in ("api.py", "__init__.py")):
        parser.exit(1, f"Missing skill_retrieval package in selected checkout: {repo}\n")
    sys.path.insert(0, str(repo))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from skill_retrieval.api import SkillSearch

    search = SkillSearch.from_paths(
        candidates=args.candidates, model_dir=args.model_dir, revision=TOKENIZER_REVISION,
        cache_dir=None,
    )
    failed = False
    with args.cases.open(encoding="utf-8") as cases, args.output.open(
        "x", encoding="utf-8", newline="\n"
    ) as output:
        for line in cases:
            case = json.loads(line)
            case_id = case["case_id"]
            try:
                result = search.search(case["current_request"], method="bm25", top_k=20)
                ids = result["ranked_skill_ids"]
                if (not isinstance(ids, list) or len(ids) != 20
                        or not all(isinstance(item, str) and item for item in ids)
                        or len(set(ids)) != 20):
                    raise ValueError("expected 20 distinct nonempty skill IDs from SkillSearch.search")
            except Exception as error:
                # B can fail on one query while the rest of the index remains usable.
                print(f"{case_id}: {type(error).__name__}: {error}", file=sys.stderr)
                failed = True
                continue
            record = {"case_id": case_id, "ranked_skill_ids": ids}
            print(json.dumps(record, ensure_ascii=False, allow_nan=False), file=output)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
