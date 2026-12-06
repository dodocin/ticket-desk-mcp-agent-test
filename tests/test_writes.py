"""Spec for the token-gated write tools.

Proves the happy path (reserve -> assign, with audit) and the guardrail: a write refuses and
mutates nothing without a valid, matching, unspent token.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import (
    Approval,
    ApprovalAction,
    AuditLog,
    Inventory,
    Order,
    OrderStatus,
    Request,
    RequestSource,
    RequestStatus,
    SeatStatus,
    SeatTier,
)
from ticketdesk.db.seed import generate
from ticketdesk.domain.approval_tokens import ApprovalError, mint_approval_token
from ticketdesk.domain.inventory import count_available
from ticketdesk.domain.writes import WriteError, assign_guests, reserve_tickets

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
EVENT = "evt_0033"  # untouched by the seeded sample activity


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "writes.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def _make_request(
    session: Session, rid: str, *, tier: str = "lower_bowl", quantity: int = 2
) -> None:
    session.add(
        Request(
            id=rid,
            raw_text="(test)",
            source=RequestSource.email,
            requester_email="ava.reyes@suiteside.example",
            requester_id="emp_001",
            parsed_json={
                "resolved_account_id": "acct_0001",
                "resolved_event_id": EVENT,
                "tier": tier,
                "quantity": quantity,
            },
            status=RequestStatus.parsed,
        )
    )
    session.flush()


def _token(session: Session, rid: str, action: ApprovalAction) -> str:
    return mint_approval_token(
        session, request_id=rid, action=action, params={}, created_by="emp_004", now=T0
    ).token


def _orders_for(session: Session, rid: str) -> int:
    return session.scalar(
        select(func.count()).select_from(Order).where(Order.request_id == rid)
    ) or 0


def test_reserve_then_assign_happy_path(session: Session) -> None:
    _make_request(session, "req_t1")
    res = reserve_tickets(
        session,
        request_id="req_t1",
        token=_token(session, "req_t1", ApprovalAction.reserve),
        approved_by="emp_004",
        now=T0,
    )
    assert len(res.seat_ids) == 2
    for sid in res.seat_ids:
        seat = session.get(Inventory, sid)
        assert seat is not None and seat.status is SeatStatus.held
    order = session.get(Order, res.order_id)
    assert order is not None and order.status is OrderStatus.reserved
    request = session.get(Request, "req_t1")
    assert request is not None and request.status is RequestStatus.allocated
    # one audit row for the reserve
    audits = list(session.scalars(select(AuditLog).where(AuditLog.entity == res.order_id)))
    assert [a.action for a in audits] == ["reserve_tickets"]

    # now assign the held seats
    ares = assign_guests(
        session,
        request_id="req_t1",
        token=_token(session, "req_t1", ApprovalAction.assign),
        order_id=res.order_id,
        guests=[("Dana Lee", None), ("Sam Fox", "sam@client.example")],
        now=T0,
    )
    assert ares.guests_assigned == 2
    for sid in res.seat_ids:
        seat = session.get(Inventory, sid)
        assert seat is not None and seat.status is SeatStatus.assigned
    order = session.get(Order, res.order_id)
    assert order is not None and order.status is OrderStatus.assigned
    request = session.get(Request, "req_t1")
    assert request is not None and request.status is RequestStatus.closed


def test_reserve_without_valid_token_writes_nothing(session: Session) -> None:
    _make_request(session, "req_t2")
    before = count_available(session, EVENT, SeatTier.lower_bowl)
    with pytest.raises(ApprovalError):
        reserve_tickets(
            session, request_id="req_t2", token="bogus", approved_by=None, now=T0
        )
    assert _orders_for(session, "req_t2") == 0
    assert count_available(session, EVENT, SeatTier.lower_bowl) == before
    request = session.get(Request, "req_t2")
    assert request is not None and request.status is RequestStatus.parsed


def test_reserve_with_wrong_action_token_refuses(session: Session) -> None:
    _make_request(session, "req_t3")
    # an 'assign' token cannot authorize a reserve
    assign_token = _token(session, "req_t3", ApprovalAction.assign)
    with pytest.raises(ApprovalError, match="authorizes 'assign'"):
        reserve_tickets(
            session, request_id="req_t3", token=assign_token, approved_by=None, now=T0
        )
    assert _orders_for(session, "req_t3") == 0


def test_failed_reserve_does_not_burn_token(session: Session) -> None:
    # asking for more seats than exist fails after the token is verified but before it's spent
    _make_request(session, "req_t4", quantity=999)
    token = _token(session, "req_t4", ApprovalAction.reserve)
    with pytest.raises(WriteError, match="not enough"):
        reserve_tickets(session, request_id="req_t4", token=token, approved_by=None, now=T0)
    approval = session.scalar(select(Approval).where(Approval.token == token))
    assert approval is not None and approval.used is False  # token survives for a retry
    assert _orders_for(session, "req_t4") == 0


def test_assign_without_valid_token_leaves_order_reserved(session: Session) -> None:
    _make_request(session, "req_t5")
    res = reserve_tickets(
        session,
        request_id="req_t5",
        token=_token(session, "req_t5", ApprovalAction.reserve),
        approved_by="emp_004",
        now=T0,
    )
    with pytest.raises(ApprovalError):
        assign_guests(
            session,
            request_id="req_t5",
            token="bogus",
            order_id=res.order_id,
            guests=[("Dana Lee", None)],
            now=T0,
        )
    order = session.get(Order, res.order_id)
    assert order is not None and order.status is OrderStatus.reserved  # unchanged
    for sid in res.seat_ids:
        seat = session.get(Inventory, sid)
        assert seat is not None and seat.status is SeatStatus.held  # still only held
