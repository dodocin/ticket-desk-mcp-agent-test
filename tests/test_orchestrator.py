"""Spec for the orchestrator spine.

Drives whole requests through submit -> rules branch -> fulfill using a mocked model, and the
manager resume paths. The seed + clock are pinned (same as the rules eval) so the decisions are
deterministic. The guardrail assertions are the point: a parked or rejected request moves zero
seats, and a manager cannot approve a hard reject.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import (
    ApprovalKind,
    AuditLog,
    Inventory,
    Order,
    Request,
    RequestSource,
    RequestStatus,
    SeatStatus,
    SeatTier,
)
from ticketdesk.db.seed import generate
from ticketdesk.domain.orchestrator import (
    NotifyEvent,
    OrchestratorError,
    approve_request,
    reject_request,
    submit_request,
)
from ticketdesk.domain.rules import DecisionKind
from ticketdesk.intake.schema import ExtractedRequest

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
REQUESTER = "ava.reyes@suiteside.example"  # Ava Reyes, emp_001, $10k approval limit
EVENT = "Los Angeles Monarchs vs Westport Condors"  # evt_0033, 110h out, untouched by seed
EVENT_ID = "evt_0033"


@pytest.fixture
def session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Session]:
    monkeypatch.setenv("SEED_BASE_DATE", "2026-12-01")
    path = tmp_path / "orch.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


class _FakeMessages:
    def __init__(self, extraction: ExtractedRequest) -> None:
        self._extraction = extraction

    def parse(self, **kwargs: Any) -> Any:
        usage = SimpleNamespace(input_tokens=80, output_tokens=15)
        return SimpleNamespace(parsed_output=self._extraction, usage=usage)


class _FakeClient:
    def __init__(self, extraction: ExtractedRequest) -> None:
        self.messages = _FakeMessages(extraction)


def _client(
    *,
    account: str,
    quantity: int,
    tier: SeatTier,
    guests: Sequence[str] = (),
) -> _FakeClient:
    """A model that extracts exactly these fields; exact names resolve cleanly in the seed."""
    return _FakeClient(
        ExtractedRequest(
            event_query=EVENT,
            account_name=account,
            quantity=quantity,
            tier=tier,
            guest_names=list(guests),
        )
    )


def _submit(session: Session, client: _FakeClient, notifier: Any = None) -> Any:
    return submit_request(
        session,
        raw_text="(test request)",
        requester_email=REQUESTER,
        source=RequestSource.email,
        now=NOW,
        client=client,
        notifier=notifier,
    )


def _orders_for(session: Session, request_id: str) -> list[Order]:
    return list(session.scalars(select(Order).where(Order.request_id == request_id)))


def _busy_seats_at(session: Session, event_id: str) -> int:
    """Held or assigned seats for an event — must stay 0 when no write was authorized."""
    return (
        session.scalar(
            select(func.count())
            .select_from(Inventory)
            .where(Inventory.event_id == event_id, Inventory.status != SeatStatus.available)
        )
        or 0
    )


# --- auto-approve ---------------------------------------------------------------------------------


def test_auto_approve_fulfills_end_to_end(session: Session) -> None:
    events: list[NotifyEvent] = []
    result = _submit(
        session,
        _client(account="Acme Corp", quantity=2, tier=SeatTier.lower_bowl,
                guests=["Dana Lee", "Sam Fox"]),
        notifier=events.append,
    )

    assert result.decision is not None
    assert result.decision.kind is DecisionKind.auto_approve
    assert result.status is RequestStatus.closed  # reserved + guests assigned
    assert result.order_id is not None
    assert len(result.seat_ids) == 2

    order = session.get(Order, result.order_id)
    assert order is not None
    assert order.approval_kind is ApprovalKind.auto
    assert order.approved_by is None
    assert _busy_seats_at(session, EVENT_ID) == 2
    assert [e.kind for e in events] == ["fulfilled"]


def test_auto_approve_without_guests_stops_at_allocated(session: Session) -> None:
    result = _submit(session, _client(account="Acme Corp", quantity=2, tier=SeatTier.lower_bowl))

    assert result.decision is not None
    assert result.decision.kind is DecisionKind.auto_approve
    assert result.status is RequestStatus.allocated  # reserved, no guests to assign yet
    assert _busy_seats_at(session, EVENT_ID) == 2


# --- needs approval -------------------------------------------------------------------------------


def test_needs_approval_parks_and_writes_nothing(session: Session) -> None:
    events: list[NotifyEvent] = []
    result = _submit(
        session,
        _client(account="City of Harbor", quantity=2, tier=SeatTier.lower_bowl),  # government
        notifier=events.append,
    )

    assert result.decision is not None
    assert result.decision.kind is DecisionKind.needs_approval
    assert result.status is RequestStatus.needs_approval
    assert result.order_id is None
    assert _orders_for(session, result.request_id) == []
    assert _busy_seats_at(session, EVENT_ID) == 0  # the guardrail: no seats moved
    assert [e.kind for e in events] == ["pending_approval"]


def test_manager_approval_resumes_and_allocates(session: Session) -> None:
    parked = _submit(session, _client(account="City of Harbor", quantity=2,
                                       tier=SeatTier.lower_bowl))
    assert parked.status is RequestStatus.needs_approval

    resumed = approve_request(session, request_id=parked.request_id, approved_by="emp_002", now=NOW)
    assert resumed.status is RequestStatus.allocated
    assert resumed.order_id is not None

    order = session.get(Order, resumed.order_id)
    assert order is not None
    assert order.approval_kind is ApprovalKind.manager
    assert order.approved_by == "emp_002"
    assert _busy_seats_at(session, EVENT_ID) == 2


def test_manager_reject_declines_and_writes_nothing(session: Session) -> None:
    parked = _submit(session, _client(account="City of Harbor", quantity=2,
                                       tier=SeatTier.lower_bowl))

    result = reject_request(session, request_id=parked.request_id, rejected_by="emp_002",
                            now=NOW, reason="not this quarter")
    assert result.status is RequestStatus.rejected
    assert _orders_for(session, parked.request_id) == []
    assert _busy_seats_at(session, EVENT_ID) == 0

    audit = session.scalars(
        select(AuditLog).where(AuditLog.action == "reject_request")
    ).all()
    assert len(audit) == 1

    # The rejection must be persisted, not just returned.
    session.expire_all()
    persisted = session.get(Request, parked.request_id)
    assert persisted is not None
    assert persisted.status is RequestStatus.rejected


# --- reject (the hard stop) -----------------------------------------------------------------------


def test_reject_closes_and_writes_nothing(session: Session) -> None:
    # Pinnacle Robotics (acct_0027) has $13,990 gifted YTD; 18 lower-bowl seats = $6,300 tips it
    # over the $20k annual cap.
    result = _submit(session, _client(account="Pinnacle Robotics", quantity=18,
                                      tier=SeatTier.lower_bowl))

    assert result.decision is not None
    assert result.decision.kind is DecisionKind.reject
    assert result.status is RequestStatus.rejected
    assert result.order_id is None
    assert _orders_for(session, result.request_id) == []
    assert _busy_seats_at(session, EVENT_ID) == 0


def test_manager_cannot_approve_a_hard_reject(session: Session) -> None:
    # Force a request that resolves to an annual-cap reject into the needs_approval state, as if a
    # manager were handed it, and prove the orchestrator still refuses to fulfill it.
    rid = "req_force"
    session.add(
        Request(
            id=rid,
            raw_text="(forced)",
            source=RequestSource.email,
            requester_email=REQUESTER,
            requester_id="emp_001",
            parsed_json={
                "event_query": EVENT,
                "resolved_event_id": EVENT_ID,
                "resolved_account_id": "acct_0027",
                "account_name": "Pinnacle Robotics",
                "quantity": 18,
                "tier": "lower_bowl",
            },
            status=RequestStatus.needs_approval,
        )
    )
    session.commit()

    with pytest.raises(OrchestratorError, match="hard reject"):
        approve_request(session, request_id=rid, approved_by="emp_002", now=NOW)

    assert _orders_for(session, rid) == []
    assert _busy_seats_at(session, EVENT_ID) == 0
    forced = session.get(Request, rid)
    assert forced is not None
    assert forced.status is RequestStatus.needs_approval  # untouched


def test_resume_refuses_a_request_not_awaiting_approval(session: Session) -> None:
    done = _submit(session, _client(account="Acme Corp", quantity=2, tier=SeatTier.lower_bowl))
    assert done.status is RequestStatus.allocated  # already fulfilled, not parked

    with pytest.raises(OrchestratorError, match="not awaiting approval"):
        approve_request(session, request_id=done.request_id, approved_by="emp_002", now=NOW)
