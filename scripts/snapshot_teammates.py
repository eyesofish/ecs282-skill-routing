"""Export reviewed teammate artifacts at immutable commits, without merging."""
import json
import subprocess
from pathlib import Path

A_COMMIT = "5b8d18727e4a0f7bd909c9c8f086f26305a8467b"
C_COMMIT = "704d04ed0f77dc4b41d58877b69ea8faff47706c"
ROOT = Path(__file__).resolve().parents[1]


def main():
    for label, commit in (("a", A_COMMIT), ("c", C_COMMIT)):
        names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", commit], cwd=ROOT, text=True).splitlines()
        selected = []
        for name in names:
            if label == "a":
                use = (name == "README.md" or name.startswith(("contracts/v1/", "scripts/data/", "src/", "data/manifests/"))
                       or name in ("data/stage1/dev_cases.jsonl", "data/stage1/dev_gold.jsonl", "data/stage1/manifest.json",
                                   "data/stage2/dev_no_history_cases.jsonl", "data/stage2/dev_gold.jsonl",
                                   "data/stage2/dev_base_manifest.json", "docs/evaluation.md", "requirements-dev.txt"))
            else:
                use = name in ("docs/INTERFACES_DRAFT.md", "docs/C_HANDOFF.md", "internal/runner/runner.go", "internal/runner/mock.go")
            if use:
                path = ROOT / ".cache/teammates" / label / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(subprocess.check_output(["git", "show", commit + ":" + name], cwd=ROOT))
                selected.append(name)
        report = {"commit": commit, "files": selected}
        (ROOT / ".cache/teammates" / label / "SNAPSHOT.json").write_text(json.dumps(report, indent=2) + "\n")
        print(label, commit, len(selected), "files exported (gold files are for A scorer only)")


if __name__ == "__main__":
    main()
