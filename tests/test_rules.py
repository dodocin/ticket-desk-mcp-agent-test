"""Spec for the compliance rules engine.

Two layers, two kinds of test:
- ``decide()`` is pure, so each rule is exercised in isolation with hand-built inputs (no DB);
- ``evaluate_request()`` is replayed against all 17 grounded eval labels on the seeded DB, proving
  the engine reproduces the decisions the golden set was authored to.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import SeatTier
from ticketdesk.db.seed import generate
from ticketdesk.domain.rules import (
    DEFAULT_LIMITS,
    Decision,
    DecisionKind,
    RulesInput,
    decide,
    evaluate_request,
    load_rule_limits,
)
from ticketdesk.intake.schema import TicketRequest
from ticketdesk.metrics.eval import EVAL_NOW, EVAL_SEED_DATE, load_cases


def _inp(**overrides: Any) -> RulesInput:
    """A clean, auto-approvable request; override one field to isolate a rule."""
    base: dict[str, Any] = dict(
        account_resolved=True,
        event_resolved=True,
        quantity=2,
        tier_named=True,
        per_seat_face_cents=9_000,  # upper bowl, under the $500 per-guest limit
        is_government=False,
        requester_limit_cents=1_000_000,  # $10k
        account_ytd_cents=100_000,  # $1k so far this year
        hours_until_event=120.0,
        is_same_day=False,
    )
    base.update(overrides)
    return RulesInput(**base)


def _codes(decision: Decision) -> set[str]:
    return {r.code for r in decision.reasons}


# --- pure rule tests -----------------------------------------------------------------------------


def test_clean_request_auto_approves() -> None:
    decision = decide(_inp(), DEFAULT_LIMITS)
    assert decision.kind is DecisionKind.auto_approve
    assert decision.reasons == []


def test_missing_quantity_needs_approval() -> None:
    decision = decide(_inp(quantity=None), DEFAULT_LIMITS)
    assert decision.kind is DecisionKind.needs_approval
    assert "missing_quantity" in _codes(decision)


def test_tier_unknown_needs_approval() -> None:
    decision = decide(_inp(tier_named=False, per_seat_face_cents=None), DEFAULT_LIMITS)
    assert decision.kind is DecisionKind.needs_approval
    assert "tier_unknown" in _codes(decision)


def test_unresolved_account_is_triage_not_reject() -> None:
    # Even with a high YTD, an unknown account can't be a reject — a human must resolve it first.
    decision = decide(
        _inp(account_resolved=False, account_ytd_cents=1_990_000), DEFAULT_LIMITS
    )
    assert decision.kind is DecisionKind.needs_approval
    assert "unresolved_account" in _codes(decision)


def test_over_per_guest_limit_needs_approval() -> None:
    decision = decide(_inp(per_seat_face_cents=150_000), DEFAULT_LIMITS)  # $1,500 courtside
    assert decision.kind is DecisionKind.needs_approval
    assert "over_per_guest_limit" in _codes(decision)


def test_over_requester_limit_needs_approval() -> None:
    # $350 x 4 = $1,400 against a $1,000 approval limit.
    decision = decide(
        _inp(per_seat_face_cents=35_000, quantity=4, requester_limit_cents=100_000),
        DEFAULT_LIMITS,
    )
    assert decision.kind is DecisionKind.needs_approval
    assert "over_requester_limit" in _codes(decision)


def test_government_account_needs_approval() -> None:
    decision = decide(_inp(is_government=True), DEFAULT_LIMITS)
    assert decision.kind is DecisionKind.needs_approval
    assert "government_account" in _codes(decision)


def test_same_day_needs_approval() -> None:
    decision = decide(_inp(is_same_day=True, hours_until_event=6.0), DEFAULT_LIMITS)
    assert decision.kind is DecisionKind.needs_approval
    assert "same_day" in _codes(decision)
    # same-day is reported on its own, not doubled with the lead-time rule
    assert "insufficient_lead_time" not in _codes(decision)


def test_insufficient_lead_time_needs_approval() -> None:
    decision = decide(_inp(hours_until_event=38.0, is_same_day=False), DEFAULT_LIMITS)
    assert decision.kind is DecisionKind.needs_approval
    assert "insufficient_lead_time" in _codes(decision)


def test_annual_cap_rejects() -> None:
    # $350 x 20 = $7,000 on top of $13,540 YTD clears the $20k cap.
    decision = decide(
        _inp(per_seat_face_cents=35_000, quantity=20, account_ytd_cents=1_354_000),
        DEFAULT_LIMITS,
    )
    assert decision.kind is DecisionKind.reject
    assert _codes(decision) == {"annual_limit_exceeded"}


def test_reject_dominates_other_flags() -> None:
    # Over the annual cap AND over the per-guest limit -> still a reject (hard stop wins).
    decision = decide(
        _inp(per_seat_face_cents=250_000, quantity=10, account_ytd_cents=1_900_000),
        DEFAULT_LIMITS,
    )
    assert decision.kind is DecisionKind.reject


def test_no_reject_when_value_not_computable() -> None:
    # High YTD but no tier -> value unknown -> can't prove a reject -> triage instead.
    decision = decide(
        _inp(tier_named=False, per_seat_face_cents=None, account_ytd_cents=1_990_000),
        DEFAULT_LIMITS,
    )
    assert decision.kind is DecisionKind.needs_approval
    assert "tier_unknown" in _codes(decision)


# --- integration: the engine reproduces every grounded eval label --------------------------------


@pytest.fixture
def eval_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setenv("SEED_BASE_DATE", EVAL_SEED_DATE)
    path = tmp_path / "rules_eval.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def test_limits_loaded_from_db_match_seed(eval_session: Session) -> None:
    limits = load_rule_limits(eval_session)
    assert limits.per_guest_cents == 50_000
    assert limits.annual_cents == 2_000_000
    assert limits.min_lead_hours == 48
    assert limits.government_manual and limits.same_day_manual


def test_engine_matches_all_grounded_labels(eval_session: Session) -> None:
    for case in load_cases():
        exp = case.expected
        tier = exp.get("tier")
        ticket = TicketRequest(
            event_query="(resolved offline)",
            resolved_event_id=exp.get("event_id"),
            resolved_account_id=exp.get("account_id"),
            quantity=exp.get("quantity"),
            tier=SeatTier(tier) if tier else None,
        )
        decision = evaluate_request(
            eval_session, ticket, requester_email=case.requester_email, now=EVAL_NOW
        )
        assert decision.kind.value == exp["decision"], (
            f"{case.id}: expected {exp['decision']}, got {decision.kind.value} "
            f"({_codes(decision)})"
        )
