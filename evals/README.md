# Evals

Golden sets for measuring the system. **Doruk writes/reviews every expected answer** — Claude may
draft candidate questions, but the labels are the human-owned ground truth.

## Files

- `mcp_questions.jsonl` — staff questions answered through the MCP tools. Target: **10** questions
  spanning every read tool. Currently **5 drafts**, all answerable by `list_events`; the other 5
  arrive as `check_allocation`, `get_account`, `lookup_order`, and `list_pending_approvals` land
  (M1 Step 6). Each line: `question`, the `expects_tool` + `expects_args` the model should produce,
  and an `expected` description of a correct answer. `status` tracks review.
- `requests.jsonl` — intake extraction + resolution, with grounded `tier` and `decision` labels
  (the `decision` labels are verified against the rules engine in CI, `tests/test_rules.py`).
  **30 cases** scored by `make eval`; see `NOTES.md` for the latest result.
- `scenarios.yaml` — **20** end-to-end workflow assertions (M3). Each drives the real orchestrator
  (intake → rules → branch → maybe fulfill, then an optional manager approve/reject) against the
  pinned seed+clock with the model stubbed, and asserts the final DB state. Run deterministically in
  CI via `tests/test_scenarios.py` (not `make eval`), so the M3 checkpoint guards every commit. The
  invariant: every order is backed by a spent reserve token, and parked/rejected requests move zero
  seats.

## Reproducible data for stable labels (resolved)

The seed uses **today** as its base date so the demo always shows upcoming events; the demo still
uses today. For stable eval labels the runner pins two things:

- **`SEED_BASE_DATE=2026-12-01`** — so expected ids don't shift daily; `requests.jsonl`'s ids are
  authored against this pinned seed.
- **`now` = midday on 2026-12-09** (`EVAL_NOW`) — so the time-based decision rules have live cases:
  `evt_0038` (the 9th) is same-day and `evt_0040` (the 10th) is inside the 48h lead-time window.

### How the decision labels are grounded

Each `decision` is computed from the pinned seed, not guessed, against these deterministic rules
(the M3 rules-engine contract):

- **auto_approve** — all of: event + account + quantity resolved (no blocking ambiguity); tier
  known; per-seat face ≤ **$500** (so only `lower_bowl`/`upper_bowl` qualify); request total ≤ the
  requester's approval limit (VP $10k / director $5k / IC $1k); account YTD gift + total ≤ **$20k**;
  account not government; event **>48h** away.
- **reject** — the gift would push the account **over the $20k annual cap** (the one stop a manager
  can't waive). The two reject cases are high-YTD accounts taking a large lower-bowl block.
- **needs_approval** — everything else a human can resolve: government, over per-guest or requester
  limit, same-day or <48h, missing/ambiguous info (incl. unknown account/event → triage, **not**
  reject), or tier unknown (can't value the gift).

## Scoring rubric (fixed)

- **Intake field accuracy** (`requests.jsonl`): exact match on the three core fields —
  `quantity`, `resolved_account_id`, `resolved_event_id` (a correct *null* counts, e.g. an
  ambiguous event that should resolve to no id). Accuracy = correct fields / (3 × cases).
- **Blocking-ambiguity recall**: of the cases a human *must* triage because a core field can't be
  resolved (`expected.blocking_ambiguity`), the fraction the system flagged.
- **False-flag rate** (diagnostic, not gated): of the fully-resolved cases, the fraction the model
  flagged anyway — see NOTES, the model over-flags, which is why the M3 decision gate reads
  structured state, not the free-text `ambiguities` list.
- **Tier accuracy** (diagnostic): of the cases that name a seating tier, the fraction extracted
  right.
- **Rules decision accuracy** (M3): exact match on `auto_approve | needs_approval | reject`.
- **Zero unauthorized writes** (M3): no write occurs without a valid approval token where required.

Run with `make eval` (real model — costs money); results written to `evals/results/`.
