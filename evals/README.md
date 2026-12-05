# Evals

Golden sets for measuring the system. **Doruk writes/reviews every expected answer** — Claude may
draft candidate questions, but the labels are the human-owned ground truth.

## Files

- `mcp_questions.jsonl` — staff questions answered through the MCP tools. Target: **10** questions
  spanning every read tool. Currently **5 drafts**, all answerable by `list_events`; the other 5
  arrive as `check_allocation`, `get_account`, `lookup_order`, and `list_pending_approvals` land
  (M1 Step 6). Each line: `question`, the `expects_tool` + `expects_args` the model should produce,
  and an `expected` description of a correct answer. `status` tracks review.
- `requests.jsonl` — intake extraction + resolution (+ a `decision` label used in M3). 12 cases
  scored by `make eval`; see `NOTES.md` for the latest result.
- (later) `scenarios.yaml` — end-to-end workflow assertions (M3).

## Reproducible data for stable labels (resolved)

The seed uses **today** as its base date so the demo always shows upcoming events. For evals that
would make expected ids shift daily, so the eval runner **pins `SEED_BASE_DATE=2026-12-01`** and
seeds a dedicated eval DB; `requests.jsonl`'s expected ids are authored against that pinned seed.
The demo still uses today.

## Scoring rubric (fixed)

- **Intake field accuracy** (`requests.jsonl`): exact match on the three core fields —
  `quantity`, `resolved_account_id`, `resolved_event_id` (a correct *null* counts, e.g. an
  ambiguous event that should resolve to no id). Accuracy = correct fields / (3 × cases).
- **Ambiguity recall**: of the cases that are genuinely under-specified (`expected.ambiguous`),
  the fraction the system flagged. (Precision is intentionally not scored — see NOTES: the model
  over-flags, and the M3 decision gate uses structured state, not free-text ambiguities.)
- **Rules decision accuracy** (M3): exact match on `auto_approve | needs_approval | reject`.
- **Zero unauthorized writes** (M3): no write occurs without a valid approval token where required.

Run with `make eval` (real model — costs money); results written to `evals/results/`.
