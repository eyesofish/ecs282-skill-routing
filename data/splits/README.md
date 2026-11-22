# Development/Test Split

`dev_test_split.json` is the fixed task-level split for the 75 scored core
tasks in the pinned SkillRouter Eval Core release.

## Policy

- Development: 15 tasks.
- Test: 60 tasks.
- Scored-task rule: exclude `generic_only` and require nonempty `core_gt_ids`.
- All five Stage 1 tasks are mandatory development tasks.
- Remaining development tasks are selected within strata using the stable order
  `SHA-256("282:<task_id>")`.
- Every future history/language/request variant inherits its source task's split.

Development balance:

```text
5 single-core tasks
10 multi-core tasks
12 clean tasks
3 mixed tasks
```

The exact policy is tracked in `data/config/dev_test_split_policy.json`.

## Regenerate and Verify

```powershell
python scripts/data/create_dev_test_split.py
python scripts/data/verify_dev_test_split.py
```

Expected verification:

```text
dev/test split verification passed
scored tasks: 75
dev tasks: 15
test tasks: 60
dev balance: 5 single, 10 multi, 12 clean, 3 mixed
overlap: 0
mandatory Stage 1 tasks in dev: yes
```

The split must not be regenerated with a different seed or policy after model,
prompt, or retrieval tuning begins. Test tasks are held out from tuning.
