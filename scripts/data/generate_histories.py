#!/usr/bin/env python3
"""Generate fixed Related/Unrelated histories (history-generation v3).

How one history is built:

1. Facts: the model sees short, verbatim fragments of a request (a "fact
   card"), never skill text or labels. Related histories use the target task's
   own facts. Unrelated histories use only the donor task's facts; the target
   request is never shown to the model and is used only to *check* for drift.
2. Skeleton: user turns follow fixed goals from prompts/history/v3/skeleton.json
   (introduce, ask about an approach, raise an edge case, ...), each filled with
   one fact. Assistant turns reply to the previous user turn.
3. Short turns: each turn is one short model call (about 90 user / 170
   assistant tokens) that may stop naturally. No minimum length is forced,
   because forcing it produced junk in the 2026-11-14 pilot.
4. Assembly: turns are added until the summed Qwen token count is inside the
   accepted range (target +/- 5%). Overshoot is trimmed at sentence
   boundaries; a small undershoot is closed by extending the last assistant
   turn with one or two sentences.
5. Quality gate: every turn is cleaned and checked (scripts/data/history_quality.py)
   and rewritten with the rejection reasons if it fails.

Checkpoints are append-only and resume-safe across Kaggle sessions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from scripts.data.create_fact_cards import FactCardError, validate_fact_cards
from scripts.data.create_stage1_cases import write_jsonl
from scripts.data.history_quality import (
    clean_turn,
    hard_issues,
    history_issues,
    missing_required_facts,
    strip_user_acknowledgement,
    target_only_terms,
    turn_issues,
)
from scripts.data.history_tokenization import (
    HistoryValidationError,
    accepted_token_range,
    count_history_tokens,
    find_history_leakage,
    validate_history_structure,
)


HISTORY_TYPES = ("related", "unrelated")
TARGET_LENGTHS = (500, 2000, 4000)
PROMPT_VERSION = "history-v3.5"
DEPENDENT_VARIANT = "dependent"
# Required facts of a history-dependent request are spread over the earliest
# user turns, at most this many facts and words per turn.
REQUIRED_FACTS_PER_TURN = 3
REQUIRED_WORDS_PER_TURN = 30
REJECTED_DRAFTS_KEY = "__rejected_drafts__"
_SENTENCE_ENDS = re.compile(r"[.!?][\"')\]]*(?=\s|$)")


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
    facts: tuple[str, ...] = ()
    forbidden_terms: frozenset[str] = field(default_factory=frozenset)
    # History-dependent requests (docs/history_dependent_requests.md): the
    # final request is the rewritten one, the facts come from the original
    # request, and every required fact must appear in the user turns.
    variant: str = ""
    original_request: str | None = None
    required_facts: tuple[str, ...] = ()

    @property
    def condition_id(self) -> str:
        base = f"{self.history_type}-{self.target_tokens}"
        return f"{self.variant}-{base}" if self.variant else base

    @property
    def case_id(self) -> str:
        return f"{self.task_id}__{self.condition_id}__v1"

    @property
    def source_request(self) -> str:
        """The request whose facts the history is written from."""
        if self.history_type == "unrelated":
            assert self.donor_request is not None
            return self.donor_request
        return self.original_request or self.current_request


@dataclass(frozen=True)
class GenerationSettings:
    """Numeric generation parameters from the history config."""

    lower: int
    upper: int
    user_min: int
    user_target: int
    user_max: int
    assistant_min: int
    assistant_target: int
    assistant_max: int
    extra_new_tokens: int = 40
    words_per_token: float = 0.75
    recent_messages: int = 4
    max_turns: int = 60
    max_turn_attempts: int = 3
    max_extension_attempts: int = 3

    @classmethod
    def from_config(cls, generation: dict, lower: int, upper: int) -> "GenerationSettings":
        turns = generation["turn_tokens"]
        return cls(
            lower=lower,
            upper=upper,
            user_min=turns["user"]["min"],
            user_target=turns["user"]["target"],
            user_max=turns["user"]["max"],
            assistant_min=turns["assistant"]["min"],
            assistant_target=turns["assistant"]["target"],
            assistant_max=turns["assistant"]["max"],
            extra_new_tokens=generation["extra_new_tokens"],
            words_per_token=generation["words_per_token"],
            recent_messages=generation["recent_messages"],
            max_turns=generation["max_turns"],
            max_turn_attempts=generation["max_turn_attempts"],
            max_extension_attempts=generation["max_extension_attempts"],
        )


# (prompt, max_new_tokens, sample_seed) -> text. sample_seed None means greedy.
GenerateText = Callable[[str, int, "int | None"], str]


def stable_seed(*parts: object) -> int:
    """A process-independent 31-bit seed (Python's hash() is randomized)."""
    digest = hashlib.sha256(":".join(map(str, parts)).encode("utf-8")).hexdigest()
    return int(digest[:8], 16) & 0x7FFFFFFF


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
    fact_cards: dict[str, dict],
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
    try:
        validate_fact_cards(list(fact_cards.values()), base_cases)
    except FactCardError as error:
        raise GenerationError(str(error)) from error

    jobs: list[HistoryJob] = []
    for task_id in sorted(requests):
        for history_type in history_types:
            if history_type not in HISTORY_TYPES:
                raise GenerationError(f"unsupported history type: {history_type}")
            donor_id = donor_map.get(task_id) if history_type == "unrelated" else None
            donor_request = requests.get(donor_id) if donor_id is not None else None
            if history_type == "unrelated" and donor_request is None:
                raise GenerationError(f"missing usable donor for {task_id}")
            fact_task = donor_id if history_type == "unrelated" else task_id
            facts = tuple(fact_cards[fact_task]["facts"])
            forbidden = (
                frozenset(target_only_terms(requests[task_id], donor_request))
                if donor_request is not None
                else frozenset()
            )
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
                        facts=facts,
                        forbidden_terms=forbidden,
                    )
                )
    return jobs


def dependent_base_cases(base_cases: list[dict], dependent: list[dict]) -> list[dict]:
    """No History cases of the history-dependent requests (underspecified on purpose)."""
    split_by_task = {case["task_id"]: case["split"] for case in base_cases}
    cases = []
    for record in sorted(dependent, key=lambda item: item["task_id"]):
        task_id = record["task_id"]
        if task_id not in split_by_task:
            raise GenerationError(f"dependent request for unknown task: {task_id}")
        condition = f"{DEPENDENT_VARIANT}-no-history"
        cases.append(
            {
                "schema_version": "1.0",
                "case_id": f"{task_id}__{condition}__v1",
                "task_id": task_id,
                "split": split_by_task[task_id],
                "condition_id": condition,
                "current_request": record["dependent_request"],
                "history": [],
            }
        )
    return cases


def plan_dependent_jobs(
    base_cases: list[dict],
    dependent: list[dict],
    fact_cards: dict[str, dict],
    history_types: tuple[str, ...] = ("related",),
    target_lengths: tuple[int, ...] = TARGET_LENGTHS,
) -> list[HistoryJob]:
    """Histories for the history-dependent requests.

    The facts and the copy check use the original request; the final request
    is the rewritten dependent request; the removed details are required
    facts. Only Related histories are supported: an Unrelated history cannot
    contain the target's details by definition.
    """
    if not history_types or set(history_types) - {"related"}:
        raise GenerationError("dependent histories support only the related type")
    requests = {case["task_id"]: case for case in base_cases}
    jobs: list[HistoryJob] = []
    for record in sorted(dependent, key=lambda item: item["task_id"]):
        task_id = record["task_id"]
        base = requests.get(task_id)
        if base is None:
            raise GenerationError(f"dependent request for unknown task: {task_id}")
        required = tuple(record["removed_details"])
        if not required:
            raise GenerationError(f"{task_id}: dependent request has no removed details")
        missing = missing_required_facts(base["current_request"], required)
        if missing:
            raise GenerationError(f"{task_id}: removed details not in the request: {missing}")
        if task_id not in fact_cards:
            raise GenerationError(f"no fact card for dependent task {task_id}")
        for history_type in history_types:
            for target in target_lengths:
                if target not in TARGET_LENGTHS:
                    raise GenerationError(f"unsupported target length: {target}")
                jobs.append(
                    HistoryJob(
                        task_id=task_id,
                        split=base["split"],
                        current_request=record["dependent_request"],
                        history_type=history_type,
                        target_tokens=target,
                        donor_task_id=None,
                        donor_request=None,
                        facts=tuple(fact_cards[task_id]["facts"]),
                        variant=DEPENDENT_VARIANT,
                        original_request=base["current_request"],
                        required_facts=required,
                    )
                )
    return jobs


def required_fact_groups(required: tuple[str, ...]) -> list[tuple[str, ...]]:
    """Split required facts, in order, into small groups for consecutive user turns."""
    groups: list[tuple[str, ...]] = []
    current: list[str] = []
    words_in_group = 0
    for fact in required:
        size = len(fact.split())
        if current and (
            len(current) >= REQUIRED_FACTS_PER_TURN
            or words_in_group + size > REQUIRED_WORDS_PER_TURN
        ):
            groups.append(tuple(current))
            current, words_in_group = [], 0
        current.append(fact)
        words_in_group += size
    if current:
        groups.append(tuple(current))
    return groups


def pack_required_groups(
    groups: list[tuple[str, ...]],
    room: int,
    settings: "GenerationSettings",
    tokenizer: object,
) -> list[tuple[str, ...]]:
    """Fallback only: merge the remaining fact groups when the budget is tight.

    A short history (for example 500 tokens) cannot hold one full exchange
    per fact group when a request has many required facts. If the remaining
    room affords fewer typical exchanges than there are groups, the facts are
    repacked, in order, into as few user turns as fit a user message (leaving
    room for the user's own words). Otherwise the groups are returned as is.
    """
    if not groups:
        return groups
    affordable = max(1, room // (settings.user_target + settings.assistant_target))
    if len(groups) <= affordable:
        return groups
    fact_budget = settings.user_max - 2 * settings.user_min
    packed: list[tuple[str, ...]] = []
    current: list[str] = []
    used = 0
    for fact in (fact for group in groups for fact in group):
        size = token_count(tokenizer, fact) + 2  # separator "; " and spacing
        if current and used + size > fact_budget:
            packed.append(tuple(current))
            current, used = [], 0
        current.append(fact)
        used += size
    if current:
        packed.append(tuple(current))
    return packed if len(packed) < len(groups) else groups


def required_facts_reserve(
    groups: list[tuple[str, ...]], settings: "GenerationSettings", tokenizer: object
) -> int:
    """Tokens the later fact groups need: their facts plus a minimal exchange each."""
    overhead = settings.user_min + settings.assistant_min + 8  # "For reference: " etc.
    return sum(
        sum(token_count(tokenizer, fact) for fact in group) + overhead for group in groups
    )


def required_fact_positions(
    history: list[dict[str, str]], required: tuple[str, ...]
) -> dict[str, int | None]:
    """Index of the first user message that contains each required fact."""
    positions: dict[str, int | None] = {}
    for fact in required:
        positions[fact] = next(
            (
                index
                for index, message in enumerate(history)
                if message["role"] == "user"
                and not missing_required_facts(message["content"], (fact,))
            ),
            None,
        )
    return positions


# --------------------------------------------------------------------------
# Prompt rendering
# --------------------------------------------------------------------------


def render_notes(facts: tuple[str, ...]) -> str:
    return "\n".join(f"- {fact}" for fact in facts)


def render_recent(history: list[dict[str, str]], limit: int) -> str:
    if not history:
        return "(none; this is the first message of the chat)"
    return "\n\n".join(
        f"{message['role'].capitalize()}: {message['content']}"
        for message in history[-limit:]
    )


def render_turn_prompt(
    template: str,
    *,
    facts: tuple[str, ...],
    history: list[dict[str, str]],
    speaker: str,
    goal: str,
    target_words: int,
    max_words: int,
    recent_limit: int,
) -> str:
    prompt = template
    replacements = {
        "{{PROJECT_NOTES}}": render_notes(facts),
        "{{RECENT_MESSAGES}}": render_recent(history, recent_limit),
        "{{SPEAKER}}": speaker,
        "{{TURN_GOAL}}": goal,
        "{{TARGET_WORDS}}": str(target_words),
        "{{MAX_WORDS}}": str(max_words),
    }
    for placeholder, value in replacements.items():
        prompt = prompt.replace(placeholder, value)
    if "{{" in prompt or "}}" in prompt:
        raise GenerationError("unresolved placeholder in turn prompt")
    return prompt


def goal_fact_schedule(
    skeleton: dict, facts: tuple[str, ...], fact_source_task: str, offset: int
) -> list[tuple[int, int]]:
    """Every (user goal, fact) pair except the intro goal, in a fixed shuffled order.

    Seeding by the fact-source task (not the target) keeps the deliberate
    property that Unrelated(A) uses the same text as Related(donor of A).
    Each pair is used once before any pair repeats, which removes the short
    repetition cycle seen in the v3.1 smoke test.
    """
    pairs = [
        (goal_index, fact_index)
        for goal_index in range(1, len(skeleton["user_goals"]))
        for fact_index in range(len(facts))
    ]
    random.Random(f"history-v3.2:{fact_source_task}:{offset}").shuffle(pairs)
    return pairs


def user_goal(
    skeleton: dict,
    facts: tuple[str, ...],
    user_index: int,
    schedule: list[tuple[int, int]],
) -> str:
    goals = skeleton["user_goals"]
    if user_index == 0:
        return goals[0].replace("{fact}", facts[0])
    goal_index, fact_index = schedule[(user_index - 1) % len(schedule)]
    return goals[goal_index].replace("{fact}", facts[fact_index])


def assistant_goal(skeleton: dict, user_index: int, offset: int) -> str:
    if (user_index + 1) % skeleton["summary_every"] == 0:
        return skeleton["assistant_summary_goal"]
    goals = skeleton["assistant_goals"]
    return goals[(user_index + offset) % len(goals)]


# --------------------------------------------------------------------------
# Turn writing and assembly
# --------------------------------------------------------------------------


def token_count(tokenizer: object, text: str) -> int:
    return len(tokenizer.encode(text, add_special_tokens=False))  # type: ignore[attr-defined]


def fit_to_cap(text: str, cap: int, tokenizer: object) -> str:
    """Return the longest sentence-complete prefix within ``cap`` tokens."""
    if token_count(tokenizer, text) <= cap:
        return text
    for match in reversed(list(_SENTENCE_ENDS.finditer(text))):
        prefix = text[: match.end()].rstrip()
        if token_count(tokenizer, prefix) <= cap:
            return prefix
    return ""


class TurnWriter:
    """Writes one checked turn, rewriting it with feedback when it fails."""

    def __init__(
        self,
        job: HistoryJob,
        template: str,
        tokenizer: object,
        generate: GenerateText,
        settings: GenerationSettings,
        stats: Counter[str] | None = None,
        draft_log: list[dict] | None = None,
        fallback: bool = False,
        inserted_log: list[dict] | None = None,
    ):
        self.job = job
        # Quality fallback: when every draft of a turn fails, keep the draft
        # with the fewest problems if none of them is a hard problem. A draft
        # whose only hard problem is a missing required fact gets the missing
        # facts appended verbatim ("For reference: ..."), logged here.
        self.fallback = fallback
        self.inserted_log = inserted_log if inserted_log is not None else []
        # Rejected drafts with their reasons, for Person A's diagnosis only.
        self.draft_log = draft_log
        self.template = template
        self.tokenizer = tokenizer
        self.generate = generate
        self.settings = settings
        # Shared across history attempts so the metadata explains every rewrite.
        self.stats: Counter[str] = stats if stats is not None else Counter()

    @property
    def rejected_drafts(self) -> int:
        return self.stats[REJECTED_DRAFTS_KEY]

    def _reject(
        self,
        reasons: list[str],
        *,
        text: str = "",
        speaker: str = "",
        message_index: int | None = None,
        turn_attempt: int | None = None,
    ) -> None:
        self.stats[REJECTED_DRAFTS_KEY] += 1
        if self.draft_log is not None:
            self.draft_log.append(
                {
                    "message_index": message_index,
                    "speaker": speaker,
                    "turn_attempt": turn_attempt,
                    "reasons": list(reasons),
                    "text": text,
                }
            )
        for reason in reasons:
            # Group variants such as "copied ... (e.g. 'x y z')" under one key.
            self.stats[re.split(r" \(e\.g\.|:|;", reason)[0]] += 1

    def _insert_required_facts(
        self, text: str, required_facts: tuple[str, ...], cap: int
    ) -> tuple[str, tuple[str, ...]]:
        """Append the facts the draft misses, verbatim, within the token cap.

        Returns ("", ()) when nothing is missing or the facts do not fit.
        """
        missing = tuple(missing_required_facts(text, required_facts))
        if not missing:
            return "", ()
        suffix = "For reference: " + "; ".join(missing)
        if suffix[-1] not in ".!?":
            suffix += "."
        room = cap - token_count(self.tokenizer, " " + suffix)
        base = fit_to_cap(text, room, self.tokenizer) if room > 0 else ""
        patched = f"{base} {suffix}" if base else suffix
        if token_count(self.tokenizer, patched) > cap:
            return "", ()
        return patched, missing

    def write(
        self,
        *,
        history: list[dict[str, str]],
        speaker: str,
        goal: str,
        target_tokens: int,
        cap: int,
        minimum: int,
        required_facts: tuple[str, ...] = (),
    ) -> str:
        settings = self.settings
        target_words = max(5, round(target_tokens * settings.words_per_token))
        max_words = max(target_words, round(cap * settings.words_per_token))
        earlier = [message["content"] for message in history]
        earlier_user = [m["content"] for m in history if m["role"] == "user"]
        # A turn is "too short" only below the configured floor AND below half
        # its target. Mildly short turns are fine: the next turn or the final
        # extension makes up the remaining length.
        floor = min(minimum, max(1, target_tokens // 2))
        reasons: list[str] = []
        best: tuple[int, int, str] | None = None
        for attempt in range(settings.max_turn_attempts):
            prompt = render_turn_prompt(
                self.template,
                facts=self.job.facts,
                history=history,
                speaker=speaker,
                goal=goal,
                target_words=target_words,
                max_words=max_words,
                recent_limit=settings.recent_messages,
            )
            if reasons:
                # v3.3 phrased this as "your previous draft was rejected ...
                # write a new draft", and the model sometimes answered it
                # ("Sure, here's a revised draft:"). v3.4 states the problem
                # as a rule and asks for the bare message.
                prompt += (
                    "\n\nAvoid this problem: "
                    + "; ".join(reasons)
                    + ". Output only the message text itself, exactly as the "
                    + speaker
                    + " would send it in the chat. Do not comment on it or on these instructions."
                    + " Write a new message that fixes this."
                )
            # First attempt: greedy. Rewrites: seeded sampling, because a greedy
            # rewrite often repeated the rejected draft (v3.2 Kaggle run). The
            # seed depends only on the case, position, and attempt, so reruns
            # on the same software/hardware reproduce the same text.
            sample_seed = (
                stable_seed(self.job.case_id, len(history), speaker, attempt)
                if attempt > 0
                else None
            )
            raw = self.generate(prompt, cap + settings.extra_new_tokens, sample_seed)
            cleaned = clean_turn(raw)
            if speaker == "user":
                cleaned = strip_user_acknowledgement(cleaned)
            text = fit_to_cap(cleaned, cap, self.tokenizer)
            if cleaned and not text:
                reasons = [f"it was too long; stay under {max_words} words"]
                self._reject(
                    reasons, text=cleaned, speaker=speaker,
                    message_index=len(history), turn_attempt=attempt + 1,
                )
                continue
            def check(candidate_text: str) -> list[str]:
                found = turn_issues(
                    candidate_text,
                    source_request=self.job.source_request,
                    earlier_turns=earlier,
                    forbidden_terms=set(self.job.forbidden_terms) or None,
                    role=speaker,
                    earlier_user_turns=earlier_user,
                    required_facts=required_facts,
                    copy_exempt=self.job.required_facts,
                )
                if candidate_text and token_count(self.tokenizer, candidate_text) < floor:
                    found.append(f"it was too short; write about {target_words} words")
                return found

            reasons = check(text)
            if not reasons:
                return text
            if self.fallback and text:
                choice, choice_reasons, inserted = text, reasons, ()
                if required_facts and hard_issues(reasons):
                    choice, inserted = self._insert_required_facts(text, required_facts, cap)
                    choice_reasons = check(choice) if choice else reasons
                if choice and not hard_issues(choice_reasons):
                    # Prefer the model's own wording, then the fewest problems.
                    candidate = (bool(inserted), len(choice_reasons), attempt, choice, inserted)
                    if best is None or candidate[:3] < best[:3]:
                        best = candidate
            self._reject(
                reasons, text=text or cleaned or raw, speaker=speaker,
                message_index=len(history), turn_attempt=attempt + 1,
            )
        if self.fallback and best is not None:
            if best[4]:
                self.inserted_log.append({"message_index": len(history), "facts": list(best[4])})
            return best[3]
        raise GenerationError(
            f"{speaker} turn failed {settings.max_turn_attempts} times: "
            + "; ".join(reasons)
        )


def assemble_history(
    job: HistoryJob,
    template: str,
    skeleton: dict,
    tokenizer: object,
    generate: GenerateText,
    settings: GenerationSettings,
    *,
    offset: int = 0,
    stats: Counter[str] | None = None,
    draft_log: list[dict] | None = None,
    fallback: bool = False,
    inserted_log: list[dict] | None = None,
) -> list[dict[str, str]]:
    """Build one history whose summed token count is inside [lower, upper]."""
    writer = TurnWriter(
        job, template, tokenizer, generate, settings, stats, draft_log,
        fallback=fallback, inserted_log=inserted_log,
    )
    history: list[dict[str, str]] = []
    counts: list[int] = []
    pair_minimum = settings.user_min + settings.assistant_min
    schedule = goal_fact_schedule(
        skeleton, job.facts, job.donor_task_id or job.task_id, offset
    )
    required_groups = required_fact_groups(job.required_facts)
    user_index = 0
    while len(history) < settings.max_turns:
        total = sum(counts)
        room = settings.upper - total
        if room < pair_minimum:
            raise GenerationError("no room left for another user/assistant exchange")

        user_cap = min(settings.user_max, room - settings.assistant_min)
        goal = user_goal(skeleton, job.facts, user_index, schedule)
        required: tuple[str, ...] = ()
        user_target = settings.user_target
        if fallback and user_index < len(required_groups):
            required_groups = required_groups[:user_index] + pack_required_groups(
                required_groups[user_index:], room, settings, tokenizer
            )
        if user_index < len(required_groups):
            required = required_groups[user_index]
            goal += " " + skeleton["required_facts_goal"].replace(
                "{required}", "; ".join(f'"{fact}"' for fact in required)
            )
            user_target += sum(token_count(tokenizer, fact) for fact in required)
        user_text = writer.write(
            history=history,
            speaker="user",
            goal=goal,
            target_tokens=min(user_target, user_cap),
            cap=user_cap,
            minimum=min(settings.user_min, user_cap),
            required_facts=required,
        )
        history.append({"role": "user", "content": user_text})
        counts.append(token_count(tokenizer, user_text))

        total = sum(counts)
        need = settings.lower - total
        room = settings.upper - total
        assistant_cap = min(settings.assistant_max, room)
        if fallback and user_index + 1 < len(required_groups):
            # Keep room for the fact groups that still need a user turn.
            reserve = required_facts_reserve(
                required_groups[user_index + 1:], settings, tokenizer
            )
            assistant_cap = max(min(settings.assistant_min, room), min(assistant_cap, room - reserve))
        if need <= settings.assistant_max:
            assistant_target = max(settings.assistant_min, (max(need, 0) + room) // 2)
        else:
            assistant_target = settings.assistant_target
        assistant_text = writer.write(
            history=history,
            speaker="assistant",
            goal=assistant_goal(skeleton, user_index, offset),
            target_tokens=min(assistant_target, assistant_cap),
            cap=assistant_cap,
            minimum=min(settings.assistant_min, assistant_cap),
        )
        history.append({"role": "assistant", "content": assistant_text})
        counts.append(token_count(tokenizer, assistant_text))

        extensions = 0
        while (
            sum(counts) < settings.lower
            and settings.upper - sum(counts) < pair_minimum
        ):
            extensions += 1
            if extensions > settings.max_extension_attempts:
                raise GenerationError("could not close the final length gap")
            need = settings.lower - sum(counts)
            room = settings.upper - sum(counts)
            previous = history[-1]["content"]
            extension = writer.write(
                history=history,
                speaker="assistant",
                goal=skeleton["extension_goal"],
                target_tokens=max(10, (need + room) // 2),
                cap=room,
                minimum=1,
            )
            # Tokenizing the joined text can differ by a token from the sum of
            # the parts, so re-fit the joined message to the remaining budget.
            combined = fit_to_cap(f"{previous} {extension}", counts[-1] + room, tokenizer)
            if not combined:
                combined = previous
            history[-1] = {"role": "assistant", "content": combined}
            counts[-1] = token_count(tokenizer, combined)

        if settings.lower <= sum(counts) <= settings.upper:
            if user_index + 1 < len(required_groups):
                raise GenerationError("history reached its length before all required facts")
            return history
        user_index += 1
    raise GenerationError(f"history exceeded {settings.max_turns} messages")


def generate_one(
    job: HistoryJob,
    template: str,
    skeleton: dict,
    tokenizer: object,
    generate: GenerateText,
    generation: dict,
    *,
    tolerance: float,
    max_history_attempts: int,
    first_attempt: int = 1,
    draft_log: list[dict] | None = None,
    quality_fallback: bool = False,
) -> dict:
    """Generate one history, retrying the whole history with a new rotation.

    ``first_attempt`` > 1 continues after attempts recorded in an earlier run.
    Each attempt number selects a different goal rotation, so a retry of a
    failed history does not repeat the same deterministic failure.

    ``quality_fallback`` (decided 2026-11-25 so that every case exists): the
    attempts keep the least-bad draft of a turn that fails every rewrite,
    unless its problems are hard ones (``hard_issues``). Length, leakage, and
    required facts are still enforced. A history that needed this is saved
    with ``quality_fallback: true`` and its remaining ``quality_issues``.
    Callers use it only after the normal retry rounds have failed.

    For history-dependent jobs (added 2026-11-26), a user draft whose only
    hard problem is a missing required fact gets the missing facts appended
    verbatim ("For reference: ..."); such turns are listed in
    ``inserted_required_facts`` (message index and facts).
    """
    if first_attempt < 1:
        raise ValueError("first_attempt must be at least 1")
    lower, upper = accepted_token_range(job.target_tokens, tolerance)
    settings = GenerationSettings.from_config(generation, lower, upper)
    errors: list[str] = []
    stats: Counter[str] = Counter()
    base_record = {
        "schema_version": "1.0",
        "case_id": job.case_id,
        "task_id": job.task_id,
        "split": job.split,
        "condition_id": job.condition_id,
        "history_type": job.history_type,
        "target_tokens": job.target_tokens,
        "donor_task_id": job.donor_task_id,
        "fact_source_task_id": job.donor_task_id or job.task_id,
    }
    if job.variant:
        base_record["variant"] = job.variant
    last_attempt = first_attempt + max_history_attempts - 1
    for attempt in range(first_attempt, last_attempt + 1):
        drafts: list[dict] | None = [] if draft_log is not None else None
        inserted: list[dict] = []
        try:
            history = assemble_history(
                job, template, skeleton, tokenizer, generate, settings,
                offset=attempt - 1, stats=stats, draft_log=drafts,
                fallback=quality_fallback, inserted_log=inserted,
            )
            validate_history_structure(history)
            leakage = find_history_leakage(history, job.current_request)
            if leakage:
                raise GenerationError("possible leakage: " + ", ".join(leakage))
            user_text = "\n".join(m["content"] for m in history if m["role"] == "user")
            missing = missing_required_facts(user_text, job.required_facts)
            if missing:
                raise GenerationError(f"required facts missing: {missing}")
            actual = count_history_tokens(history, tokenizer)
            if not lower <= actual <= upper:
                raise GenerationError(f"actual token count {actual} outside {lower}-{upper}")
        except (GenerationError, HistoryValidationError, ValueError) as error:
            errors.append(str(error))
            continue
        finally:
            if draft_log is not None and drafts:
                draft_log.extend(
                    {"case_id": job.case_id, "history_attempt": attempt, **draft}
                    for draft in drafts
                )
        extra = (
            {"required_fact_message_index": required_fact_positions(history, job.required_facts)}
            if job.required_facts
            else {}
        )
        # Only the fallback re-checks here; a normal success is unchanged.
        remaining = history_issues(
            history,
            source_request=job.source_request,
            forbidden_terms=set(job.forbidden_terms) or None,
            required_facts=job.required_facts,
        ) if quality_fallback else []
        if hard_issues(remaining):
            errors.append("history check failed: " + "; ".join(remaining[:3]))
            continue
        if remaining or inserted:
            extra.update({"quality_fallback": True, "quality_issues": remaining})
        if inserted:
            extra["inserted_required_facts"] = inserted
        rejected_total = stats.pop(REJECTED_DRAFTS_KEY, 0)
        return {
            **base_record,
            **extra,
            "actual_tokens": actual,
            "message_count": len(history),
            "rejected_turn_drafts": rejected_total,
            "rejection_reasons": dict(stats.most_common()),
            "attempt_count": attempt,
            "status": "success",
            "history": history,
        }
    rejected_total = stats.pop(REJECTED_DRAFTS_KEY, 0)
    return {
        **base_record,
        "rejected_turn_drafts": rejected_total,
        "rejection_reasons": dict(stats.most_common()),
        "attempt_count": last_attempt,
        "status": "error",
        "error": errors[-1] if errors else "generation failed without an error message",
    }


# --------------------------------------------------------------------------
# Checkpoints and materialization
# --------------------------------------------------------------------------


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


def next_history_attempt(record: dict | None, config_id: str) -> int:
    """First attempt number for a (re)generation of this case.

    Generation is deterministic, so retrying a failed history with the same
    attempt numbers reproduces the same failure. A retry therefore continues
    after the attempts already recorded by a failed run of the same config.
    """
    if not record or record.get("status") != "error" or record.get("config_id") != config_id:
        return 1
    previous = record.get("attempt_count")
    if isinstance(previous, int) and not isinstance(previous, bool) and previous >= 1:
        return previous + 1
    return 1


def checkpoint_success_is_safe(
    record: dict, job: HistoryJob, config_id: str, *, quality_fallback: bool = False
) -> bool:
    """Reuse a saved success only if it came from this config and still passes.

    A flagged quality-fallback success counts only with ``quality_fallback``,
    and then only its hard problems disqualify it.
    """
    if record.get("status") != "success" or record.get("config_id") != config_id:
        return False
    try:
        history = validate_history_structure(record.get("history"))
    except HistoryValidationError:
        return False
    if find_history_leakage(history, job.current_request):
        return False
    issues = history_issues(
        history,
        source_request=job.source_request,
        forbidden_terms=set(job.forbidden_terms) or None,
        required_facts=job.required_facts,
    )
    if record.get("quality_fallback"):
        return quality_fallback and not hard_issues(issues)
    return not issues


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


# --------------------------------------------------------------------------
# Model backend
# --------------------------------------------------------------------------


class QwenBackend:
    """Pinned Hugging Face Transformers backend used on a single GPU."""

    def __init__(
        self,
        model_id: str,
        revision: str,
        seed: int,
        allow_cpu: bool,
        repetition_penalty: float,
        retry_sampling: dict | None = None,
    ):
        # Sampling settings used only for rewrite attempts, e.g.
        # {"temperature": 0.7, "top_p": 0.9}.
        self.retry_sampling = dict(retry_sampling or {})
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
        self.repetition_penalty = repetition_penalty
        self.tokenizer = AutoTokenizer.from_pretrained(model_id, revision=revision)
        on_gpu = torch.cuda.is_available()
        self.model = AutoModelForCausalLM.from_pretrained(
            model_id,
            revision=revision,
            dtype=torch.float16 if on_gpu else torch.float32,
            # One 3B fp16 model fits on one T4; splitting across GPUs is slower.
            device_map={"": 0} if on_gpu else None,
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
        self, prompt: str, max_new_tokens: int, sample_seed: int | None = None
    ) -> str:
        messages = [{"role": "user", "content": prompt}]
        inputs = self.tokenizer.apply_chat_template(
            messages,
            add_generation_prompt=True,
            tokenize=True,
            return_dict=True,
            return_tensors="pt",
        ).to(self.model.device)
        sampling: dict = {"do_sample": False}
        if sample_seed is not None:
            self.torch.manual_seed(sample_seed)
            sampling = {"do_sample": True, **self.retry_sampling}
        with self.torch.inference_mode():
            # No min_new_tokens: the model must be free to end its turn.
            output = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                repetition_penalty=self.repetition_penalty,
                use_cache=True,
                pad_token_id=self.tokenizer.eos_token_id,
                **sampling,
            )
        generated = output[0, inputs["input_ids"].shape[-1] :]
        return self.tokenizer.decode(generated, skip_special_tokens=True)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base-cases", type=Path, default=Path("data/stage2/test_no_history_cases.jsonl")
    )
    parser.add_argument(
        "--donors", type=Path, default=Path("data/stage2/unrelated_donors.json")
    )
    parser.add_argument(
        "--fact-cards", type=Path, default=Path("data/stage2/test_fact_cards.jsonl")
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
    parser.add_argument(
        "--dependent-requests",
        type=Path,
        help="generate histories for these history-dependent requests instead of "
        "the main matrix (e.g. data/stage2/history_dependent_requests.jsonl)",
    )
    parser.add_argument(
        "--rejected-drafts",
        type=Path,
        help="append every rejected turn draft with its reasons to this JSONL file "
        "(Person A diagnosis only; never model input)",
    )
    parser.add_argument("--task-limit", type=int)
    parser.add_argument("--task-offset", type=int, default=0)
    parser.add_argument("--retry-errors", action="store_true")
    parser.add_argument(
        "--quality-fallback",
        action="store_true",
        help="after the normal retry rounds: regenerate failed histories keeping the "
        "least-bad draft of a failing turn (flagged in the metadata), and accept "
        "such flagged histories when resuming or materializing",
    )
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
        config_id = config["config_id"]
        decisions = config["implementation_decisions"]
        generation = decisions["generation"]
        proposal = config["proposal_requirements"]
        all_base_cases = read_jsonl(args.base_cases)
        dependent_records = (
            read_jsonl(args.dependent_requests) if args.dependent_requests else None
        )
        source_base_cases = all_base_cases
        if dependent_records is not None:
            # Task selection (--task-offset/--task-limit) runs over the
            # dependent tasks only.
            dependent_tasks = {record["task_id"] for record in dependent_records}
            all_base_cases = [c for c in all_base_cases if c["task_id"] in dependent_tasks]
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
        fact_cards = {card["task_id"]: card for card in read_jsonl(args.fact_cards)}
        if dependent_records is not None:
            jobs = plan_dependent_jobs(
                source_base_cases,
                dependent_records,
                fact_cards,
                tuple(decisions["dependent_histories"]["history_types"]),
                tuple(proposal["target_lengths_tokens"]),
            )
            selected = {case["task_id"] for case in base_cases}
            base_cases = [
                case
                for case in dependent_base_cases(source_base_cases, dependent_records)
                if case["task_id"] in selected
            ]
        else:
            jobs = plan_jobs(
                all_base_cases,
                load_donor_map(args.donors),
                fact_cards,
                tuple(proposal["history_types"]),
                tuple(proposal["target_lengths_tokens"]),
            )
        if selected_task_ids is not None:
            jobs = [job for job in jobs if job.task_id in selected_task_ids]
        print(f"config: {config_id}")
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
                if not checkpoint_success_is_safe(
                    latest.get(job.case_id, {}), job, config_id,
                    quality_fallback=args.quality_fallback,
                )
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
            generation["repetition_penalty"],
            generation["retry_sampling"],
        )
        template = Path(decisions["prompts"]["turn"]).read_text("utf-8")
        skeleton = read_json(Path(decisions["prompts"]["skeleton"]))
        for index, job in enumerate(jobs, start=1):
            existing = latest.get(job.case_id)
            if existing and checkpoint_success_is_safe(
                existing, job, config_id, quality_fallback=args.quality_fallback
            ):
                print(f"[{index}/{len(jobs)}] skip {job.case_id}: success")
                continue
            if existing and existing.get("status") == "error" and not args.retry_errors:
                print(
                    f"[{index}/{len(jobs)}] skip {job.case_id}: "
                    "checkpoint needs --retry-errors"
                )
                continue
            first_attempt = next_history_attempt(existing, config_id)
            note = f" (continuing at attempt {first_attempt})" if first_attempt > 1 else ""
            print(f"[{index}/{len(jobs)}] generate {job.case_id}{note}", flush=True)
            backend.reset_peak_memory()
            started = time.perf_counter()
            drafts: list[dict] | None = [] if args.rejected_drafts else None
            record = generate_one(
                job,
                template,
                skeleton,  # type: ignore[arg-type]
                backend.tokenizer,
                backend.generate,
                generation,
                tolerance=decisions["length_tolerance_fraction"],
                max_history_attempts=generation["max_history_attempts"],
                first_attempt=first_attempt,
                draft_log=drafts,
                quality_fallback=args.quality_fallback,
            )
            if args.rejected_drafts and drafts:
                args.rejected_drafts.parent.mkdir(parents=True, exist_ok=True)
                with args.rejected_drafts.open("a", encoding="utf-8", newline="\n") as handle:
                    for draft in drafts:
                        handle.write(json.dumps({"config_id": config_id, **draft}, ensure_ascii=False) + "\n")
            peak_memory = backend.peak_memory_bytes()
            record.update(
                {
                    "config_id": config_id,
                    "model_id": decisions["model_id"],
                    "model_revision": decisions["model_revision"],
                    "tokenizer_id": decisions["tokenizer_id"],
                    "tokenizer_revision": decisions["tokenizer_revision"],
                    "prompt_version": PROMPT_VERSION,
                    "seed": decisions["seed"],
                    "generation_seconds": round(time.perf_counter() - started, 6),
                    "peak_gpu_memory_bytes_by_device": peak_memory,
                    "peak_gpu_memory_total_bytes": sum(peak_memory),
                }
            )
            append_checkpoint(args.checkpoint, record)
            latest[job.case_id] = record
            detail = (
                f"messages={record['message_count']} tokens={record['actual_tokens']} "
                f"rejected_drafts={record['rejected_turn_drafts']}"
                if record["status"] == "success"
                else f"error={record['error']}"
            )
            if record.get("quality_fallback"):
                detail += f" QUALITY_FALLBACK issues={len(record['quality_issues'])}"
            top_reasons = list(record["rejection_reasons"].items())[:3]
            if top_reasons:
                detail += " top_rejections=" + "; ".join(
                    f"{reason} x{count}" for reason, count in top_reasons
                )
            print(
                f"  status={record['status']} attempts={record['attempt_count']} "
                f"{detail} seconds={record['generation_seconds']:.0f}",
                flush=True,
            )

        failures = [
            job.case_id
            for job in jobs
            if not checkpoint_success_is_safe(
                    latest.get(job.case_id, {}), job, config_id,
                    quality_fallback=args.quality_fallback,
                )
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
