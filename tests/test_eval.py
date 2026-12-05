"""Spec for the eval scoring logic (pure — no model calls)."""

from __future__ import annotations

from ticketdesk.intake.schema import TicketRequest
from ticketdesk.metrics.eval import Case, aggregate, score_case


def _ticket(**kwargs: object) -> TicketRequest:
    kwargs.setdefault("event_query", "x")
    return TicketRequest(**kwargs)  # type: ignore[arg-type]


def test_score_all_correct() -> None:
    expected = {"quantity": 4, "account_id": "acct_1", "event_id": "evt_1"}
    ticket = _ticket(quantity=4, resolved_account_id="acct_1", resolved_event_id="evt_1")
    score = score_case(expected, ticket)
    assert score == {"quantity": True, "account_id": True, "event_id": True, "flagged": False}


def test_score_counts_null_event_as_correct_when_expected_null() -> None:
    expected = {"quantity": 2, "account_id": "acct_1", "event_id": None}
    ticket = _ticket(quantity=2, resolved_account_id="acct_1", resolved_event_id=None,
                     ambiguities=["two events match"])
    score = score_case(expected, ticket)
    assert score["event_id"] is True
    assert score["flagged"] is True


def test_failed_intake_scores_all_wrong() -> None:
    expected = {"quantity": 4, "account_id": "acct_1", "event_id": "evt_1"}
    score = score_case(expected, None)
    assert score == {"quantity": False, "account_id": False, "event_id": False, "flagged": False}


def test_aggregate_field_accuracy_and_recall() -> None:
    cases = [
        Case("c1", "clean", "t", "e", "email", {"quantity": 4, "account_id": "a", "event_id": "e1",
                                                 "ambiguous": False}),
        Case("c2", "ambiguous_event", "t", "e", "email", {"quantity": 2, "account_id": "a",
                                                          "event_id": None, "ambiguous": True}),
    ]
    scores = [
        {"quantity": True, "account_id": True, "event_id": True, "flagged": False},
        {"quantity": True, "account_id": True, "event_id": False, "flagged": True},
    ]
    summary = aggregate(cases, scores)
    assert summary["fields_total"] == 6
    assert summary["fields_correct"] == 5
    assert summary["field_accuracy"] == round(5 / 6, 4)
    assert summary["ambiguity_recall"] == 1.0  # the one ambiguous case was flagged
