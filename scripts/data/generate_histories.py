#!/usr/bin/env python3
"""Generate fixed Related/Unrelated histories with resume-safe checkpoints."""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from scripts.data.create_stage1_cases import write_jsonl
from scripts.data.history_tokenization import (
    HistoryValidationError,
    accepted_token_range,
    count_history_tokens,
    find_history_leakage,
    validate_history_structure,
)


HISTORY_TYPES = ("related", "unrelated")
TARGET_LENGTHS = (500, 2000, 4000)
MESSAGE_ROLES = ("user", "assistant", "user", "assistant")
MESSAGE_WEIGHTS = (2, 3, 2, 3)


class GenerationError(RuntimeError):
    """Raised when configuration, inputs, or model output is invalid."""


@dataclass(frozen=True)
class HistoryJob:
    """One fixed history condition for one source task."""

    task_id: str
    split: str
    current_request: str
    history_type: str
    target_tokens: int
    donor_task_id: str | None
    donor_request: str | None

    @property
    def condition_id(self) -> str:
        return f"{self.history_type}-{self.target_tokens}"

    @property
    def case_id(self) -> str:
        return f"{self.task_id}__{self.condition_id}__v1"


def read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise GenerationError(f"cannot read JSON from {path}: {error}") from error


def read_jsonl(path: Path) -> list[dict]:
    records: list[dict] = []
    try:
        with path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, start=1):
                if not line.strip():
                    continue
                value = json.loads(line)
                if not isinstance(value, dict):
                    raise GenerationError(f"expected object at {path}:{line_number}")
                records.append(value)
    except (OSError, json.JSONDecodeError) as error:
        raise GenerationError(f"cannot read JSONL from {path}: {error}") from error
    return records


def load_donor_map(path: Path) -> dict[str, str]:
    value = read_json(path)
    if not isinstance(value, dict) or not isinstance(value.get("pairs"), list):
        raise GenerationError("donor file must contain a pairs list")
    result: dict[str, str] = {}
    for pair in value["pairs"]:
        if not isinstance(pair, dict):
            raise GenerationError("donor pair must be an object")
        target = pair.get("target_task_id")
        donor = pair.get("donor_task_id")
        if not isinstance(target, str) or not isinstance(donor, str):
            raise GenerationError("donor pair must contain string task IDs")
        if target in result:
            raise GenerationError(f"duplicate donor target: {target}")
        if target == donor:
            raise GenerationError(f"task cannot donate to itself: {target}")
        result[target] = donor
    return result


def plan_jobs(
    base_cases: list[dict],
    donor_map: dict[str, str],
    history_types: tuple[str, ...] = HISTORY_TYPES,
    target_lengths: tuple[int, ...] = TARGET_LENGTHS,
) -> list[HistoryJob]:
    """Build the deterministic Cartesian product of tasks and conditions."""
    requests: dict[str, str] = {}
    splits: dict[str, str] = {}
    for case in base_cases:
        task_id = case.get("task_id")
        request = case.get("current_request")
        split = case.get("split")
        if not isinstance(task_id, str) or not isinstance(request, str):
            raise GenerationError("base case is missing task_id or current_request")
        if split not in {"dev", "test"} or case.get("history") != []:
            raise GenerationError(f"invalid base no-history case: {task_id}")
        if task_id in requests:
            raise GenerationError(f"duplicate base task: {task_id}")
        requests[task_id] = request
        splits[task_id] = split

    jobs: list[HistoryJob] = []
    for task_id in sorted(requests):
        for history_type in history_types:
            if history_type not in HISTORY_TYPES:
                raise GenerationError(f"unsupported history type: {history_type}")
            donor_id = donor_map.get(task_id) if history_type == "unrelated" else None
            donor_request = requests.get(donor_id) if donor_id is not None else None
            if history_type == "unrelated" and donor_request is None:
                raise GenerationError(f"missing usable donor for {task_id}")
            for target in target_lengths:
                if target not in TARGET_LENGTHS:
                    raise GenerationError(f"unsupported target length: {target}")
                jobs.append(
                    HistoryJob(
                        task_id=task_id,
                        split=splits[task_id],
                        current_request=requests[task_id],
                        history_type=history_type,
                        target_tokens=target,
                        donor_task_id=donor_id,
                        donor_request=donor_request,
                    )
                )
    return jobs


def allocate_tokens(total: int) -> tuple[int, int, int, int]:
    """Allocate an exact token total across four messages with 2:3:2:3 weights."""
    if total < len(MESSAGE_ROLES):
        raise GenerationError("message token budget is too small")
    weight_total = sum(MESSAGE_WEIGHTS)
    allocations = [total * weight // weight_total for weight in MESSAGE_WEIGHTS]
    for index in range(total - sum(allocations)):
        allocations[-1 - (index % len(allocations))] += 1
    return tuple(allocations)  # type: ignore[return-value]


def conversation_so_far(history: list[dict[str, str]]) -> str:
    if not history:
        return "(none; this is the first message)"
    return "\n\n".join(
        f"{message['role'].upper()}:\n{message['content']}" for message in history
    )


def render_message_prompt(
    template: str,
    job: HistoryJob,
    role: str,
    message_index: int,
    minimum_tokens: int,
    maximum_tokens: int,
    history: list[dict[str, str]],
) -> str:
    prompt = template.replace("{{CURRENT_REQUEST}}", job.current_request)
    prompt = prompt.replace("{{MESSAGE_ROLE}}", role)
    prompt = prompt.replace("{{MESSAGE_INDEX}}", str(message_index))
    prompt = prompt.replace("{{MIN_MESSAGE_TOKENS}}", str(minimum_tokens))
    prompt = prompt.replace("{{MAX_MESSAGE_TOKENS}}", str(maximum_tokens))
    prompt = prompt.replace("{{CONVERSATION_SO_FAR}}", conversation_so_far(history))
    if job.history_type == "unrelated":
        if job.donor_request is None:
            raise GenerationError(f"missing donor request for {job.case_id}")
        prompt = prompt.replace("{{DONOR_REQUEST}}", job.donor_request)
    if "{{" in prompt or "}}" in prompt:
        raise GenerationError(f"unresolved prompt placeholder for {job.case_id}")
    return prompt


def clean_message_response(text: str, role: str) -> str:
    """Normalize one plain-text model message without parsing structured output."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        stripped = "\n".join(lines).strip()
    lowered = stripped.lower()
    for prefix in (f"{role}:", f"{role} message:"):
        if lowered.startswith(prefix):
            stripped = stripped[len(prefix) :].lstrip()
            break
    if not stripped:
        raise GenerationError("model returned an empty message")
    return stripped


def generate_one(
    job: HistoryJob,
    template: str,
    tokenizer: object,
    generate_text: Callable[[str, int, int], str],
    *,
    tolerance: float,
    max_new_tokens: int,
    max_attempts: int,
) -> dict:
    """Generate four plain-text messages within the accepted token range."""
    lower, upper = accepted_token_range(job.target_tokens, tolerance)
    minimums = allocate_tokens(lower)
    maximums = allocate_tokens(upper)
    if max(maximums) > max_new_tokens:
        raise GenerationError("per-message token budget exceeds max_new_tokens")
    errors: list[str] = []
    for attempt in range(1, max_attempts + 1):
        history: list[dict[str, str]] = []
        try:
            for index, role in enumerate(MESSAGE_ROLES):
                prompt = render_message_prompt(
                    template,
                    job,
                    role,
                    index + 1,
                    minimums[index],
                    maximums[index],
                    history,
                )
                if attempt > 1:
                    prompt += (
                        f"\n\nRetry instruction {attempt}: A previous deterministic "
                        "draft failed an automated content or length check. Use "
                        "substantially different wording. Never write the exact "
                        "phrases 'skill ID' or 'ground truth', including when "
                        "explaining that they should not be discussed."
                    )
                response = generate_text(prompt, minimums[index], maximums[index])
                history.append(
                    {"role": role, "content": clean_message_response(response, role)}
                )
            validate_history_structure(history)
            leakage_flags = find_history_leakage(history, job.current_request)
            if leakage_flags:
                raise GenerationError(
                    "possible leakage: " + ", ".join(leakage_flags)
                )
            actual = count_history_tokens(history, tokenizer)
        except (GenerationError, HistoryValidationError, ValueError) as error:
            errors.append(str(error))
            continue
        if lower <= actual <= upper:
            return {
                "schema_version": "1.0",
                "case_id": job.case_id,
                "task_id": job.task_id,
                "split": job.split,
                "condition_id": job.condition_id,
                "history_type": job.history_type,
                "target_tokens": job.target_tokens,
                "actual_tokens": actual,
                "donor_task_id": job.donor_task_id,
                "attempt_count": attempt,
                "status": "success",
                "history": history,
                "message_min_tokens": list(minimums),
                "message_max_tokens": list(maximums),
            }
        errors.append(f"actual token count {actual} is outside {lower}-{upper}")
    return {
        "schema_version": "1.0",
        "case_id": job.case_id,
        "task_id": job.task_id,
        "split": job.split,
        "condition_id": job.condition_id,
        "history_type": job.history_type,
        "target_tokens": job.target_tokens,
        "donor_task_id": job.donor_task_id,
        "attempt_count": max_attempts,
        "status": "error",
        "error": errors[-1] if errors else "generation failed without an error message",
    }


def append_checkpoint(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def latest_checkpoint_records(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    latest: dict[str, dict] = {}
    for record in read_jsonl(path):
        case_id = record.get("case_id")
        if not isinstance(case_id, str):
            raise GenerationError("checkpoint record is missing case_id")
        latest[case_id] = record
    return latest


def checkpoint_success_is_safe(record: dict, job: HistoryJob) -> bool:
    """Return whether a saved success still passes current content safeguards."""
    if record.get("status") != "success":
        return False
    try:
        history = validate_history_structure(record.get("history"))
    except HistoryValidationError:
        return False
    return not find_history_leakage(history, job.current_request)


def materialize_cases(
    base_cases: list[dict], records: dict[str, dict], jobs: list[HistoryJob]
) -> tuple[list[dict], list[dict]]:
    """Build model-safe cases and separate generation metadata."""
    base_by_task = {case["task_id"]: case for case in base_cases}
    selected_tasks = {job.task_id for job in jobs}
    cases = [base_by_task[task_id] for task_id in sorted(selected_tasks)]
    metadata: list[dict] = []
    for job in jobs:
        record = records.get(job.case_id)
        if record is None or record.get("status") != "success":
            raise GenerationError(f"missing successful checkpoint for {job.case_id}")
        history = validate_history_structure(record.get("history"))
        cases.append(
            {
                "schema_version": "1.0",
                "case_id": job.case_id,
                "task_id": job.task_id,
                "split": job.split,
                "condition_id": job.condition_id,
                "current_request": job.current_request,
                "history": history,
            }
        )
        metadata.append({key: value for key, value in record.items() if key != "history"})
    return cases, metadata


class QwenBackend:
    """Pinned Hugging Face Transformers backend used on Kaggle GPU."""

    def __init__(self, model_id: str, revision: str, seed: int, allow_cpu: bool):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as error:
            raise GenerationError(
                "install Transformers, Accelerate, Safetensors, and a compatible PyTorch"
            ) from error
        if not torch.cuda.is_available() and not allow_cpu:
            raise GenerationError("CUDA GPU not found; use Kaggle GPU or pass --allow-cpu")
        random.seed(seed)
        torch.manual_seed(seed)
        if torch.cuda.is_available():
            torch.cuda.manual_seed_all(seed)
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision)
        dtype = torch.float16 if torch.cuda.is_available() else torch.float32
        self.model = AutoModelForCausalLM.from_pretrained(
            model_id,
            revision=revision,
            dtype=dtype,
            device_map="auto",
        )
        self.model.generation_config.do_sample = False
        self.model.generation_config.temperature = None
        self.model.generation_config.top_p = None
        self.model.generation_config.top_k = None
        self.model.eval()

    def reset_peak_memory(self) -> None:
        if self.torch.cuda.is_available():
            for device_index in range(self.torch.cuda.device_count()):
                self.torch.cuda.reset_peak_memory_stats(device_index)

    def peak_memory_bytes(self) -> list[int]:
        if not self.torch.cuda.is_available():
            return []
        return [
            self.torch.cuda.max_memory_allocated(device_index)
            for device_index in range(self.torch.cuda.device_count())
        ]

    def generate(
        self, prompt: str, min_new_tokens: int, max_new_tokens: int
    ) -> str:
        messages = [{"role": "user", "content": prompt}]
        inputs = self.tokenizer.apply_chat_template(
            messages,
            add_generation_prompt=True,
            tokenize=True,
            return_dict=True,
            return_tensors="pt",
        ).to(self.model.device)
        with self.torch.inference_mode():
            output = self.model.generate(
                **inputs,
                min_new_tokens=min_new_tokens,
                max_new_tokens=max_new_tokens,
                do_sample=False,
                use_cache=True,
                pad_token_id=self.tokenizer.eos_token_id,
            )
        generated = output[0, inputs["input_ids"].shape[-1] :]
        return self.tokenizer.decode(generated, skip_special_tokens=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-cases", type=Path, default=Path("data/stage2/test_no_history_cases.jsonl")
    )
    parser.add_argument(
        "--donors", type=Path, default=Path("data/stage2/unrelated_donors.json")
    )
    parser.add_argument(
        "--config", type=Path, default=Path("data/config/history_generation_v1.json")
    )
    parser.add_argument(
        "--checkpoint", type=Path, default=Path("data/stage2/work/history_checkpoint.jsonl")
    )
    parser.add_argument(
        "--output-cases", type=Path, default=Path("data/stage2/test_cases.jsonl")
    )
    parser.add_argument(
        "--output-metadata",
        type=Path,
        default=Path("data/stage2/history_metadata.jsonl"),
    )
    parser.add_argument("--task-limit", type=int)
    parser.add_argument("--task-offset", type=int, default=0)
    parser.add_argument("--max-attempts", type=int)
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument("--allow-cpu", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--materialize-only", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        config = read_json(args.config)
        if not isinstance(config, dict):
            raise GenerationError("history config must be an object")
        decisions = config["implementation_decisions"]
        proposal = config["proposal_requirements"]
        all_base_cases = read_jsonl(args.base_cases)
        if args.task_offset < 0:
            raise GenerationError("task-offset must be nonnegative")
        ordered_base_cases = sorted(all_base_cases, key=lambda item: item["task_id"])
        base_cases = ordered_base_cases[args.task_offset :]
        selected_task_ids: set[str] | None = None
        if args.task_limit is not None:
            if args.task_limit <= 0:
                raise GenerationError("task-limit must be positive")
            base_cases = base_cases[: args.task_limit]
        if args.task_offset or args.task_limit is not None:
            selected_task_ids = {case["task_id"] for case in base_cases}
        if not base_cases:
            raise GenerationError("task selection is empty")
        donors = load_donor_map(args.donors)
        jobs = plan_jobs(
            all_base_cases,
            donors,
            tuple(proposal["history_types"]),
            tuple(proposal["target_lengths_tokens"]),
        )
        if selected_task_ids is not None:
            jobs = [job for job in jobs if job.task_id in selected_task_ids]
        print(f"planned tasks: {len(base_cases)}")
        print(f"planned generated histories: {len(jobs)}")
        print(f"planned total cases including No History: {len(base_cases) + len(jobs)}")
        if args.dry_run:
            return 0

        latest = latest_checkpoint_records(args.checkpoint)
        if args.materialize_only:
            failures = [
                job.case_id
                for job in jobs
                if not checkpoint_success_is_safe(latest.get(job.case_id, {}), job)
            ]
            if failures:
                raise GenerationError(
                    f"cannot materialize: {len(failures)} histories are not successful"
                )
            cases, metadata = materialize_cases(base_cases, latest, jobs)
            write_jsonl(args.output_cases, cases)
            write_jsonl(args.output_metadata, metadata)
            print(f"wrote {len(cases)} complete cases to {args.output_cases}")
            print(f"wrote {len(metadata)} generation records to {args.output_metadata}")
            return 0

        backend = QwenBackend(
            decisions["model_id"],
            decisions["model_revision"],
            decisions["seed"],
            args.allow_cpu,
        )
        templates = {
            history_type: Path(decisions["prompts"][history_type]).read_text("utf-8")
            for history_type in HISTORY_TYPES
        }
        max_attempts = args.max_attempts or decisions["generation"]["max_attempts"]
        for index, job in enumerate(jobs, start=1):
            existing = latest.get(job.case_id)
            if existing and checkpoint_success_is_safe(existing, job):
                print(f"[{index}/{len(jobs)}] skip {job.case_id}: {existing['status']}")
                continue
            if existing and not args.retry_errors:
                print(
                    f"[{index}/{len(jobs)}] skip {job.case_id}: "
                    "checkpoint needs --retry-errors"
                )
                continue
            print(f"[{index}/{len(jobs)}] generate {job.case_id}", flush=True)
            backend.reset_peak_memory()
            started = time.perf_counter()
            record = generate_one(
                job,
                templates[job.history_type],
                backend.tokenizer,
                backend.generate,
                tolerance=decisions["length_tolerance_fraction"],
                max_new_tokens=decisions["generation"]["max_new_tokens"],
                max_attempts=max_attempts,
            )
            peak_memory = backend.peak_memory_bytes()
            record.update(
                {
                    "model_id": decisions["model_id"],
                    "model_revision": decisions["model_revision"],
                    "tokenizer_id": decisions["tokenizer_id"],
                    "tokenizer_revision": decisions["tokenizer_revision"],
                    "prompt_version": "history-v2",
                    "seed": decisions["seed"],
                    "generation_seconds": round(time.perf_counter() - started, 6),
                    "peak_gpu_memory_bytes_by_device": peak_memory,
                    "peak_gpu_memory_total_bytes": sum(peak_memory),
                }
            )
            append_checkpoint(args.checkpoint, record)
            latest[job.case_id] = record
            print(f"  status={record['status']} attempts={record['attempt_count']}")

        failures = [
            job.case_id
            for job in jobs
            if not checkpoint_success_is_safe(latest.get(job.case_id, {}), job)
        ]
        if failures:
            print(f"error: {len(failures)} histories are not successful", file=sys.stderr)
            print("rerun with --retry-errors after reviewing the checkpoint", file=sys.stderr)
            return 2
        cases, metadata = materialize_cases(base_cases, latest, jobs)
        write_jsonl(args.output_cases, cases)
        write_jsonl(args.output_metadata, metadata)
    except (KeyError, OSError, GenerationError, HistoryValidationError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"wrote {len(cases)} complete cases to {args.output_cases}")
    print(f"wrote {len(metadata)} generation records to {args.output_metadata}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
