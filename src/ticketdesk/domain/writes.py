"""Token-gated writes: the only code that moves seats or creates orders.

Each function spends a single-use approval token *first* (binding the write to an approved request
and action) and only then mutates. A missing or invalid token raises before anything changes — this
is the "zero writes without approval" guarantee the M3 checkpoint is about. Every successful write
appends an ``audit_log`` row. The caller owns the transaction and commits.

Seat movement itself is delegated to the existing inventory state machine (``hold_seats`` /
``assign_seats``), which is already all-or-nothing, so a half-done order can't happen.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from ticketdesk.db.models import (
    ApprovalAction,
    ApprovalKind,
    Order,
    OrderGuest,
    OrderStatus,
    Request,
    RequestStatus,
    SeatTier,
)
from ticketdesk.domain.approval_tokens import verify_approval_token
from ticketdesk.domain.audit import record_audit
from ticketdesk.domain.inventory import assign_seats, find_block, hold_seats
from ticketdesk.ids import new_id


class WriteError(Exception):
    """A write could not proceed (bad request state, no inventory). Safe to show the caller."""


@dataclass(frozen=True)
class ReserveResult:
    order_id: str
    seat_ids: list[str]
    block_total_cents: int
    status: str


@dataclass(frozen=True)
class AssignResult:
    order_id: str
    seat_ids: list[str]
    guests_assigned: int
    status: str


def _require(value: object, message: str) -> None:
    if value is None:
        raise WriteError(message)


def reserve_tickets(
    session: Session,
    *,
    request_id: str,
    token: str,
    approved_by: str | None,
    now: datetime,
) -> ReserveResult:
    """Hold a block of seats for an approved request. Requires a valid ``reserve`` token.

    Reads what to reserve (account, event, tier, quantity) from the request's stored resolution, so
    the write can't drift from what was approved. ``approved_by`` is the manager's id, or ``None``
    for the auto-approve path. The token is verified first (the gate) and only spent once the
    reserve succeeds, so a recoverable failure (no inventory) doesn't burn a valid approval.
    """
    approval = verify_approval_token(
        session, token=token, request_id=request_id, action=ApprovalAction.reserve, now=now
    )

    request = session.get(Request, request_id)
    _require(request, f"no such request {request_id}")
    assert request is not None  # for the type checker; _require already raised otherwise
    parsed = request.parsed_json or {}
    account_id = parsed.get("resolved_account_id")
    event_id = parsed.get("resolved_event_id")
    tier_value = parsed.get("tier")
    quantity = parsed.get("quantity")
    if not (account_id and event_id and tier_value and quantity):
        raise WriteError("request is not fully resolved (needs account, event, tier, quantity)")

    block = find_block(session, str(event_id), int(quantity), SeatTier(tier_value))
    if not block:
        raise WriteError(f"not enough {tier_value} seats available for {event_id}")
    seat_ids = [s.id for s in block]
    block_total = sum(s.face_value for s in block)

    order_id = new_id("ord")
    session.add(
        Order(
            id=order_id,
            request_id=request_id,
            account_id=account_id,
            event_id=event_id,
            approval_kind=ApprovalKind.auto if approved_by is None else ApprovalKind.manager,
            approved_by=approved_by,
            status=OrderStatus.reserved,
        )
    )
    session.flush()
    hold_seats(session, seat_ids, order_id)
    request.status = RequestStatus.allocated
    approval.used = True  # spend the token now that the write has succeeded

    actor = approved_by or "system:auto"
    record_audit(
        session,
        actor=actor,
        action="reserve_tickets",
        entity=order_id,
        after={
            "request_id": request_id,
            "event_id": event_id,
            "tier": tier_value,
            "quantity": int(quantity),
            "seat_ids": seat_ids,
            "block_total_cents": block_total,
        },
        reason="reserve authorized by single-use token",
    )
    return ReserveResult(order_id, seat_ids, block_total, OrderStatus.reserved.value)


def assign_guests(
    session: Session,
    *,
    request_id: str,
    token: str,
    order_id: str,
    guests: Sequence[tuple[str, str | None]],
    now: datetime,
) -> AssignResult:
    """Assign the held seats of an order to named guests. Requires a valid ``assign`` token.

    ``guests`` is ``(name, email)`` pairs, matched to the order's seats in id order. There must not
    be more guests than held seats. The token is spent only once the assign succeeds.
    """
    approval = verify_approval_token(
        session, token=token, request_id=request_id, action=ApprovalAction.assign, now=now
    )

    order = session.get(Order, order_id)
    _require(order, f"no such order {order_id}")
    assert order is not None
    if order.request_id != request_id:
        raise WriteError("order does not belong to this request")

    seat_ids = sorted(seat.id for seat in order.seats)
    if len(guests) > len(seat_ids):
        raise WriteError(
            f"{len(guests)} guests for {len(seat_ids)} seats — more guests than seats"
        )

    assign_seats(session, seat_ids)
    for i, (name, email) in enumerate(guests):
        session.add(
            OrderGuest(
                id=new_id("og"),
                order_id=order_id,
                seat_id=seat_ids[i],
                guest_name=name,
                guest_email=email,
            )
        )
    order.status = OrderStatus.assigned
    request = session.get(Request, request_id)
    if request is not None:
        request.status = RequestStatus.closed
    approval.used = True  # spend the token now that the write has succeeded

    record_audit(
        session,
        actor=order.approved_by or "system:auto",
        action="assign_guests",
        entity=order_id,
        after={"seat_ids": seat_ids, "guests": [g[0] for g in guests]},
        reason="assignment authorized by single-use token",
    )
    return AssignResult(order_id, seat_ids, len(guests), OrderStatus.assigned.value)
