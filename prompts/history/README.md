# History Prompts

Only the active version is kept in the working tree.

| Version | Status | Files |
|---|---|---|
| v3 (config `history-generation-v3.3`) | **Active** | `v3/turn.md` (one-turn prompt), `v3/skeleton.json` (turn goals) |
| v2 | Removed. Failed manual review on 2026-11-14 | In Git history up to commit `d4f8ed1` |
| v1 | Removed. Produced invalid JSON | In Git history up to commit `d4f8ed1` |

How the v3 prompt and skeleton are used: `docs/history_generation.md`.
Why v1 and v2 were retired: `docs/reviews/v2_pilot_2026-11-14.md`.

After the configuration is frozen, any prompt change needs a new `config_id`
in `data/config/history_generation_v1.json` and a full regeneration.
