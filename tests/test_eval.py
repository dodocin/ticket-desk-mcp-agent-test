"""Spec for the eval scoring logic (pure — no model calls)."""

from __future__ import annotations

from ticketdesk.intake.schema import TicketRequest
from ticketdesk.metrics.eval import Case, aggregate, score_case


def _ticket(**kwargs: object) -> TicketRequest:
    kwargs.setdefault("event_query", "x")
    return TicketRequest(**kwargs)  # type: ignore[arg-type]


def test_score_all_correct() -> None:
    expected = {"quantity": 4, "account_id": "acct_1", "event_id": "evt_1", "tier": "lower_bowl"}
    ticket = _ticket(quantity=4, resolved_account_id="acct_1", resolved_event_id="evt_1",
                     tier="lower_bowl")
    score = score_case(expected, ticket)
    assert score == {"quantity": True, "account_id": True, "event_id": True,
                     "flagged": False, "tier_ok": True}


def test_score_counts_null_event_as_correct_when_expected_null() -> None:
    expected = {"quantity": 2, "account_id": "acct_1", "event_id": None}
    ticket = _ticket(quantity=2, resolved_account_id="acct_1", resolved_event_id=None,
                     ambiguities=["two events match"])
    score = score_case(expected, ticket)
    assert score["event_id"] is True
    assert score["flagged"] is True


def test_score_tier_wrong_when_mismatched() -> None:
    expected = {"quantity": 2, "account_id": "a", "event_id": "e", "tier": "courtside"}
    ticket = _ticket(quantity=2, resolved_account_id="a", resolved_event_id="e", tier="lower_bowl")
    assert score_case(expected, ticket)["tier_ok"] is False


def test_failed_intake_scores_all_wrong() -> None:
    expected = {"quantity": 4, "account_id": "acct_1", "event_id": "evt_1"}
    score = score_case(expected, None)
    assert score == {"quantity": False, "account_id": False, "event_id": False,
                     "flagged": False, "tier_ok": False}


def test_aggregate_fields_blocking_recall_and_false_flags() -> None:
    cases = [
        # Fully resolved, flagged anyway -> a false flag.
        Case("c1", "clean", "t", "e", "email",
             {"quantity": 4, "account_id": "a", "event_id": "e1",
              "tier": "lower_bowl", "blocking_ambiguity": False}),
        # A core field unresolvable -> a blocking case that must be flagged.
        Case("c2", "ambiguous_event", "t", "e", "email", {"quantity": 2, "account_id": "a",
                                                           "event_id": None,
                                                           "blocking_ambiguity": True}),
    ]
    scores = [
        {"quantity": True, "account_id": True, "event_id": True, "flagged": True, "tier_ok": False},
        {"quantity": True, "account_id": True, "event_id": False, "flagged": True, "tier_ok": True},
    ]
    summary = aggregate(cases, scores)
    assert summary["fields_total"] == 6
    assert summary["fields_correct"] == 5
    assert summary["field_accuracy"] == round(5 / 6, 4)
    assert summary["blocking_recall"] == 1.0  # the one blocking case was flagged
    assert summary["false_flag_rate"] == 1.0  # the one resolvable case was (wrongly) flagged
    assert summary["tier_accuracy"] == 0.0  # the one tiered case got its tier wrong
