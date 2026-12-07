"""Pending-approval queries for the read tools."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Account, Employee, Event, Request, RequestStatus


@dataclass(frozen=True)
class PendingApproval:
    request_id: str
    requester_name: str | None
    requester_email: str
    raw_text: str
    quantity: int | None
    account_name: str | None
    event_name: str | None
    created_at: datetime


def _parsed_field(parsed: dict[str, Any] | None, key: str) -> Any:
    return parsed.get(key) if parsed else None


def list_pending_approvals(session: Session, manager_id: str) -> list[PendingApproval]:
    """Requests awaiting approval from the given manager (their direct reports' needs_approval).

    Resolves the account and event names from each request's parsed fields when present.
    """
    stmt = (
        select(Request)
        .join(Employee, Request.requester_id == Employee.id)
        .where(Request.status == RequestStatus.needs_approval, Employee.manager_id == manager_id)
        .order_by(Request.created_at)
    )
    pending: list[PendingApproval] = []
    for req in session.scalars(stmt):
        requester = session.get(Employee, req.requester_id) if req.requester_id else None
        account_id = _parsed_field(req.parsed_json, "resolved_account_id")
        event_id = _parsed_field(req.parsed_json, "resolved_event_id")
        account = session.get(Account, account_id) if account_id else None
        event = session.get(Event, event_id) if event_id else None
        pending.append(
            PendingApproval(
                request_id=req.id,
                requester_name=requester.name if requester else None,
                requester_email=req.requester_email,
                raw_text=req.raw_text,
                quantity=_parsed_field(req.parsed_json, "quantity"),
                account_name=account.name if account else None,
                event_name=event.name if event else None,
                created_at=req.created_at,
            )
        )
    return pending
