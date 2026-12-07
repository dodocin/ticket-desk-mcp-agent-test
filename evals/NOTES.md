# Eval notes

## Intake (M2) — grounded run

Set: `requests.jsonl`, **30 cases** (seeded `SEED_BASE_DATE=2026-12-01`, clock pinned to midday on
the 9th so the same-day and <48h lead-time events are live). Model: `claude-haiku-5-5`.

**Result: field accuracy 100% (90/90), tier accuracy 100% (28/28), blocking-ambiguity recall 100%
(6/6), false-flag rate 100% (24/24), cost ~$0.0060 (~$0.0002/request).**

### What the set now exercises

The first cut was too easy (every event reference was unique and clean). This set grounds each case
in the actual pinned seed and spreads across the decision space the M3 rules engine must get right:

- **Boundaries:** a same-day event (`evt_0038`, the 9th) and a <48h lead-time event (`evt_0040`,
  the 10th) — two near-identical "Chicago Peaks" home games one day apart, which also gives a
  genuinely **ambiguous event** (`r07`: "the Chicago Peaks game" ties three "Peaks" fixtures → no id).
- **Grounded decision labels** computed from the seed, not guessed: per-seat tier face value vs the
  $500 per-guest limit; request total vs the requester's approval limit (VP $10k / director $5k /
  IC $1k); account YTD gift + total vs the $20k annual cap.
- **Two true rejects** (`r16`, `r17`): a lower-bowl block that pushes a high-YTD account
  (Pinnacle Robotics $13,990; Firstlight Insurance $13,540) over the $20k annual cap — the one hard
  stop a manager can't waive. Everything else risky (government, over per-guest/requester limit,
  same-day, missing/ambiguous info, **tier unknown**) is `needs_approval`, not reject.
- **Tier extraction:** the model maps free text ("upper-bowl", "courtside", "lower-bowl") to the
  seat-tier enum; `r13` omits a tier on an otherwise-clean request → `needs_approval` (can't value
  the gift). `r01` is the same event/account **with** a tier → `auto_approve`. That pair is the
  point of the new `tier` field.

Field + tier accuracy are 100% because extraction and the deterministic resolver handle this set
cleanly (including the misspelled account `r03` and the chitchat `r05`). The discriminating signal
now lives in the **decision labels**, scored once the rules engine exists (M3), and in the
diagnostic below.

### Finding (now quantified): the model over-flags — false-flag rate 100%

Every one of the 13 fully-resolved cases came back with a non-empty `ambiguities` list, including
the five clean auto-approves. Recall on genuinely-blocking cases is also 100%, so the list is a fine
*reminder* for a human but useless as an *auto-approve gate*: "`ambiguities` is empty" would never
fire.

**Why it matters for M3:** the auto-approve rule must gate on **structured resolution state** — both
ids resolved, quantity present, tier known, per-seat ≤ $500, total ≤ requester limit, YTD+total ≤
$20k, not government, event >48h away — never on the model's free-text `ambiguities`. This is the
project's core principle (decisions are code, not model judgment), so the over-flagging is a reason
to lean on structured signals, not a prompt bug to chase. We may still tighten the prompt later to
cut noise, but the decision path must never depend on it. (False-flag rate stays a diagnostic here,
not a gated metric.)

### Scope note

30 cases, grown from 17 → 30 in M4 across the same categories (the 13 new cases grounded against the
seed, with decision + resolution verified deterministically before the real-model run). The
MCP-question eval (running Claude *with* the tools) is a separate harness, added after the intake
runner.
