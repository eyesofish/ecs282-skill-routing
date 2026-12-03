"""Run from the repository root: python -m scripts.benchmark [options]."""
import sys

from skill_retrieval.cli import main


if __name__ == "__main__":
    sys.argv.insert(1, "benchmark")
    main()
