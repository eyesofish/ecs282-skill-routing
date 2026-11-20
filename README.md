# ECS 282 Skill Routing

Research project on query rewriting and independent skill retrieval in long
conversations.

## Person A Stage 1 Quickstart

Prepare the pinned SkillRouter Eval Core Hard pool:

```powershell
python scripts/data/prepare_eval_core.py
```

Generate the five answer-free development cases and separate gold labels:

```powershell
python scripts/data/create_stage1_cases.py
```

Run all available Person A checks:

```powershell
python scripts/integration/check_person_a_handoff.py
```

Documentation:

- `data/README.md`: main Person A structure, usage, outputs, and push checklist.
- `docs/stage1_handoff.md`: A/B/C files and first-integration procedure.
- `docs/evaluation.md`: metrics, validation, and incomplete-run behavior.
- `PERSON_A_PROGRESS.md`: implementation status and remaining work.
