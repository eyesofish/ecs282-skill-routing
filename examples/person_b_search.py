"""Small in-process C handoff example; no rewriting or Go transport."""
import argparse
import json

from skill_retrieval.api import SkillSearch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", required=True)
    parser.add_argument("--method", choices=["bm25", "e5", "rrf"], default="bm25")
    args = parser.parse_args()
    search = SkillSearch.from_paths(
        ".cache/dataset/candidates.jsonl", ".models/multilingual-e5-base",
        revision="d128750597153bb5987e10b1c3493a34e5a4502a",
        cache_dir=".cache/full-e5" if args.method != "bm25" else None,
        batch_size=32, num_threads=6,
    )
    print(json.dumps(search.search(args.query, method=args.method), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
