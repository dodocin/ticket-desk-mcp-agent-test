# Evals

Golden sets for measuring the system. **Doruk writes/reviews every expected answer** — Claude may
draft candidate questions, but the labels are the human-owned ground truth.

## Files

- `mcp_questions.jsonl` — staff questions answered through the MCP tools. Target: **10** questions
  spanning every read tool. Currently **5 drafts**, all answerable by `list_events`; the other 5
  arrive as `check_allocation`, `get_account`, `lookup_order`, and `list_pending_approvals` land
  (M1 Step 6). Each line: `question`, the `expects_tool` + `expects_args` the model should produce,
  and an `expected` description of a correct answer. `status` tracks review.
- (later) `requests.jsonl` — intake extraction + rules decision (M2).
- (later) `scenarios.yaml` — end-to-end workflow assertions (M3).

## Open decision: reproducible data for stable labels

The seed uses **today** as its base date so the demo always shows upcoming events. That makes
expected answers with concrete counts/dates **non-reproducible** — the data shifts daily.

**Proposed fix (to resolve when we build the eval runner):** add a `SEED_BASE_DATE` config
(default = today). The demo keeps using today; **eval runs pin a fixed date**, so the golden
answers stay stable and comparable run-to-run. Until that lands, the draft `expected` fields are
written qualitatively (what a correct answer asserts) rather than hard-coded values.

## Scoring rubric

To be fixed before labels are finalized (M2): exact match for IDs/quantities, normalized for names,
defined ambiguity-recall, and "zero unauthorized writes where approval is required".
