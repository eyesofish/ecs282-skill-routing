"""Run .venv Python offline with all writable library caches inside the repo.

Example: .venv/bin/python -B -m scripts.project_python -m unittest discover -s tests -v
"""
import os
import sys
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    expected = root / ".venv"
    if Path(sys.prefix).resolve() != expected.resolve():
        raise SystemExit("Run this wrapper with the project's .venv/bin/python")
    cache = root / ".cache"
    env = dict(os.environ)
    for key, relative in {"TMPDIR": "tmp", "XDG_CACHE_HOME": "xdg",
                          "HF_HOME": "huggingface", "TORCH_HOME": "torch",
                          "PIP_CACHE_DIR": "pip", "PYTHONPYCACHEPREFIX": "pycache"}.items():
        path = cache / relative
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false",
               OMP_NUM_THREADS="2", MKL_NUM_THREADS="2", PIP_CONFIG_FILE=os.devnull)
    os.chdir(root)
    os.execve(sys.executable, [sys.executable] + sys.argv[1:], env)


if __name__ == "__main__":
    main()
