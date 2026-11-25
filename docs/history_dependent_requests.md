# History-Dependent Diagnostic Requests

The proposal (sections 3.1, 4.2, 5.2) adds a separate diagnostic set of **20
history-dependent requests** to the 420 main cases.

## Why

In the main experiment every final request is complete on its own, so earlier
conversation can only distract. That tests whether history *hurts* retrieval,
but not whether a method can *use* history when it is needed. Real users often
write "do the same for the file I mentioned". For such a request:

- **Query Only** sees only the final message and should fail;
- **Fixed Window** recovers the missing details only if they fall inside the
  window;
- **Query Rewriting** should read the history and restore them.

The 20 dependent requests measure exactly this (RQ1 for dependent requests,
RQ2). Their results are reported **separately** from the 420 main cases.

## What a Record Contains

`data/stage2/history_dependent_requests.jsonl`, one record per task:

| Field | Meaning |
|---|---|
| `dependent_id` | `<task_id>__dependent__v1` |
| `task_id`, `split` | A held-out test task. Its gold labels are unchanged (`data/stage2/test_gold.jsonl`) |
| `dependent_request` | The final request, rewritten so that explicit details are replaced by references to earlier turns ("the file I shared earlier", "the two analyses we discussed") |
| `removed_details` | The removed details, **copied exactly** from the original request. These identify the task (domain, operation, tool, key files). **Every nonempty history for this record must contain all of them** |
| `blocked_terms` | Key words that must not appear in `dependent_request` (whole-word match) |
| `review` | Manual review: `status` (`pending`, `accepted`, `revised`, `rejected`), `reviewer`, `notes` |

The original request is not duplicated; the verifier reads it from
`data/stage2/test_no_history_cases.jsonl`.

## How the 20 Tasks Were Selected

Policy: `data/config/history_dependent_selection.json`. Test tasks whose
original request has at most 180 words, ordered by
SHA-256(`"282:dependent:" + task_id`), first 20. Only the request text and a
fixed hash order were used, never gold labels or retrieval results. Short
requests can be made dependent by removing a few explicit details and leave
room for history in the 256-token retrieval budget. The selection contains
5 single-label and 15 multi-label tasks.

## Rules (checked by `scripts/data/verify_history_dependent_requests.py`)

1. Exactly the 20 tasks given by the policy, sorted, all in the test split.
2. Every removed detail is an exact substring of the original request and does
   not remain in the dependent request.
3. No blocked term and no gold skill ID or name appears in the dependent request.
4. The dependent request refers back to earlier turns, is shorter than the
   original, and has at most 80 words.
5. Review status is one of the allowed values. `--require-reviewed` fails
   unless all 20 are `accepted` or `revised` (use it before freezing).

```bash
python -m scripts.data.verify_history_dependent_requests
python -m scripts.data.verify_history_dependent_requests --review-sheet docs/reviews/history_dependent_requests_review.md
```

## Manual Review (required for all 20)

Open `docs/reviews/history_dependent_requests_review.md` (each record next to
its original request) and check:

1. **Underspecified alone:** the dependent request does not reveal which
   skill is needed.
2. **Same task:** the dependent request plus the removed details gives back
   the original task, with nothing changed and no new requirement.
3. **Natural:** it reads like a real follow-up message.

Record the decision in the `review` field of the JSONL file, then regenerate
the review sheet. Note that some dependent requests also refer to output
formats or column names "as I showed you". Those are needed to *do* the task
but not to *route* it, so they are not required facts; the histories may
mention them.

## Review Result (2026-11-18)

All 20 records were reviewed against the three checks (assisted review,
requested by Person A; reviewer and notes are stored in each record):

- **10 accepted** unchanged.
- **10 revised** because leftover wording still pointed to the task type:
  `topology` (networking), `for the projection` (GIS), `base case` /
  `least-cost operating point` (power systems), `Maven` (Java), `speedup
  targets for 4 workers` (parallelization), `sheet name` (Excel output),
  `create the drivers` (fuzzing), `loss function` / `trainer file` (ML
  training), `rules file` / `traffic` / `alert` (IDS rules), and a list of
  includes and ioctls (kernel driver). Each revised record was rechecked, and
  the leaking words were added to `blocked_terms`.

`python -m scripts.data.verify_history_dependent_requests --require-reviewed`
passes. Person A should still read the review sheet once before the
configuration is frozen.

## Still Open

- **Condition matrix (decided 2026-11-23, issue #11).** No History plus
  Related 500/2,000/4,000 = 80 cases (60 generated histories), confirmed by
  Person C. Unrelated histories are not used: they cannot contain the details
  by definition. The 80 cases are delivered separately from the 420 main cases,
  with their generation config and case-file SHA-256, and analyzed with
  `dependent-no-history` as the baseline.
- **Histories.** v3.4 adds `--dependent-requests` to
  `scripts/data/generate_histories.py`. The removed details become required
  facts: they are split into groups (at most 3 details and 30 words per turn),
  added word for word to the earliest user turns, and every turn and the
  finished history are checked for them (case, quotes, and backticks are
  ignored; the detail must stand on its own, so `/root/mass_report.json.bak`
  does not count as `/root/mass_report.json`, nor does
  `/tmp/work/../root/mass_report.json`, `./root/...`, `~/root/...`, `${WORK}/root/...`, `C:/root/...`, or the backup
  `/root/mass_report.json~`, and
  `nthreads=40` does not count as `nthreads=4`). The metadata records which message holds each group. Only Related
  histories are planned (`implementation_decisions.dependent_histories`,
  confirmed by C in issue #11). These 20 requests are test tasks, so their
  histories must not be used to tune the generator; test the option on dev
  tasks first.
