# Version 1 Data Contracts

These JSON Schemas define the first integration boundary between Persons A, B,
and C. JSONL files contain one object per line matching the relevant schema.

| Artifact | Schema | Producer | Consumer |
|---|---|---|---|
| Hard candidate library | `candidate.schema.json` | A | B |
| Experiment cases | `case.schema.json` | A | C |
| Gold labels | `gold-label.schema.json` | A | A only |
| Retrieval predictions | `prediction.schema.json` | C | A |

Predictions are keyed by `case_id`, because one source `task_id` will later have
multiple history conditions. Gold labels are keyed by `task_id` and must remain
separate from experiment cases and all model prompts.

Candidate records intentionally contain only `skill_id`, `name`, `description`,
and `body`. Dataset revision and schema version are recorded once in the
candidate sidecar manifest instead of being repeated 79,141 times.

Run the contract tests from the repository root:

```powershell
python -m unittest tests.test_contracts -v
```
