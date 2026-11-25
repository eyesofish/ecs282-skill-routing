"""Serve Person B's retrieval interface over the runner's UTF-8 JSONL pipes."""

import argparse
import json
import os
from pathlib import Path
import sys
import traceback


TOKENIZER_REVISION = "d128750597153bb5987e10b1c3493a34e5a4502a"
WINDOW_TOKENS = 256


def fixed_window(search, current, history):
    """Keep the current request, then a chronological tail of the latest messages."""
    current_tokens = search.prepare_query(current)["query_tokens_before"]
    tail = ""
    kept = 0
    partial = False
    if current_tokens < WINDOW_TOKENS:
        for message in reversed(history):
            label = "\n" + message["role"] + ": "
            content = message["content"]
            candidate_tail = label + content + tail
            if search.prepare_query(current + candidate_tail)["query_tokens_before"] <= WINDOW_TOKENS:
                tail = candidate_tail
                kept += 1
                continue

            # Cut the source at E5 token boundaries, preserving its Unicode and
            # checking each candidate with B's full prefix/special-token policy.
            # Re-encoding a suffix can change its tokenization at the cut.
            offsets = search.policy.tokenizer(content, add_special_tokens=False,
                                              return_offsets_mapping=True)["offset_mapping"]
            for start, _ in offsets[-WINDOW_TOKENS:]:
                if start == 0 or not content[start:].strip():
                    continue
                candidate_tail = label + content[start:] + tail
                if search.prepare_query(current + candidate_tail)["query_tokens_before"] <= WINDOW_TOKENS:
                    tail = candidate_tail
                    kept += 1
                    partial = True
                    break
            break

    return {"assembled_query": current + tail, "current_tokens_before": current_tokens,
            "history_messages_total": len(history), "history_messages_kept": kept,
            "partial_oldest": partial, "history_clipped": partial or kept < len(history)}


def dispatch(search, request):
    if not isinstance(request, dict) or request.get("strategy") != "fixed_window":
        return search.request(request)

    window = fixed_window(search, request["query"], request["history"])
    response = search.request({"request_id": request["request_id"], "method": request["method"],
                               "top_k": request["top_k"], "query": window["assembled_query"]})
    if response["status"] == "ok":
        response["window"] = window
    return response


def serve(args, output):
    repo = Path(args.retrieval_repo).resolve()
    package = repo / "skill_retrieval"
    if not (package / "__init__.py").is_file() or not (package / "api.py").is_file():
        raise SystemExit(f"Missing skill_retrieval package in selected checkout: {repo}")
    sys.path.insert(0, str(repo))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from skill_retrieval.api import SkillSearch

    runtime = {} if args.cache_dir is None else {
        "device": args.device, "batch_size": args.batch_size, "num_threads": args.num_threads,
    }
    search = SkillSearch.from_paths(
        candidates=args.candidates, model_dir=args.model_dir,
        revision=TOKENIZER_REVISION, cache_dir=args.cache_dir, **runtime,
    )
    print('{"status":"ready"}', file=output, flush=True)
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            response = {"request_id": None, "status": "error",
                        "error": {"code": "invalid_request", "message": str(exc)}}
        else:
            try:
                response = dispatch(search, request)
            except Exception as exc:
                request_id = request.get("request_id") if isinstance(request, dict) else None
                response = {"request_id": request_id, "status": "error",
                            "error": {"code": "retrieval_failed", "message": str(exc) or type(exc).__name__}}
        print(json.dumps(response, ensure_ascii=False, allow_nan=False), file=output, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--retrieval-repo", required=True)
    parser.add_argument("--candidates", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--cache-dir")
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--num-threads", type=int, default=6)
    args = parser.parse_args()
    # Protect the protocol from both print() and native libraries writing to fd 1.
    with os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", newline="\n") as protocol:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        try:
            serve(args, protocol)
        except Exception:
            # Go aborts the worker immediately after protocol EOF. Emit the
            # root cause while the protocol is still open, before unwinding.
            traceback.print_exc(file=sys.stderr)
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
