"""Order lookup for the read tools: status, seats, guests, approver."""

from __future__ import annotations

from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Employee, Order
from ticketdesk.domain.accounts import get_account


@dataclass(frozen=True)
class GuestView:
    name: str
    email: str | None
    seat_id: str | None


@dataclass(frozen=True)
class OrderSummary:
    id: str
    status: str
    account_name: str
    event_name: str
    event_starts_local: str
    approval_kind: str
    approved_by: str | None
    seat_ids: list[str] = field(default_factory=list)
    guests: list[GuestView] = field(default_factory=list)


def _summarize(session: Session, order: Order) -> OrderSummary:
    event = order.event
    local = event.starts_at.astimezone(ZoneInfo(event.venue.timezone))
    approver = session.get(Employee, order.approved_by) if order.approved_by else None
    return OrderSummary(
        id=order.id,
        status=order.status.value,
        account_name=order.account.name,
        event_name=event.name,
        event_starts_local=local.strftime("%Y-%m-%d %I:%M %p %Z"),
        approval_kind=order.approval_kind.value,
        approved_by=approver.name if approver else None,
        seat_ids=sorted(seat.id for seat in order.seats),
        guests=[GuestView(g.guest_name, g.guest_email, g.seat_id) for g in order.guests],
    )


def lookup_order(
    session: Session, order_id: str | None = None, account_name: str | None = None
) -> list[OrderSummary]:
    """Look up orders by order id (one) or by account name/id (all of that account's orders).

    Returns an empty list if nothing matches. Provide exactly one of the two arguments.
    """
    if order_id is not None:
        order = session.get(Order, order_id)
        return [_summarize(session, order)] if order else []

    if account_name is not None:
        account = get_account(session, account_name)
        if account is None:
            return []
        orders = session.scalars(
            select(Order).where(Order.account_id == account.id).order_by(Order.id)
        )
        return [_summarize(session, o) for o in orders]

    return []
