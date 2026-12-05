# Eval notes

## Intake (M2) — first measured run

Set: `requests.jsonl`, 12 cases (seeded with `SEED_BASE_DATE=2026-12-01` for reproducible ids).
Model: `claude-haiku-5-5`.

**Result: field accuracy 100% (36/36), ambiguity recall 1.0, cost ~$0.002.** No misses to write up.
(The field metric is exact match on `quantity`, `resolved_account_id`, `resolved_event_id`.)

### Finding: the model over-flags ambiguity (low ambiguity *precision*)

Every case — including clean ones (r01, r07) — came back with at least one ambiguity, usually a soft
"no date given for the game". Recall is perfect (it flags everything that's genuinely ambiguous), but
precision is poor (it also flags things that are fine).

**Why it matters for M3:** the auto-approve rule must NOT be "the `ambiguities` list is empty" — with
this model behavior, nothing would ever auto-approve. Instead the rules engine should gate on
**structured resolution state** (both ids resolved, quantity present, value under limit, not
government, event >48h away), not on the model's free-text ambiguities. This is consistent with the
project's core principle — *decisions are code, not model judgment* — so the over-flagging is a reason
to lean on structured signals, not a bug to fix in the prompt. We may still tighten the extraction
prompt later to reduce noise, but the decision path should never depend on it.

### Scope note

Currently 12 cases (the "smaller trustworthy set" we agreed to start with). Grows toward 30 in M4,
spanning the same categories. The MCP-question eval (running Claude *with* the tools) is a separate
harness, added after the intake runner.
