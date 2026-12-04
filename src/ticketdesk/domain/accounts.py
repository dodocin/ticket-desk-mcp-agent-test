"""Account lookup for the read tools."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Account, Employee


@dataclass(frozen=True)
class AccountSummary:
    id: str
    name: str
    industry: str
    is_government: bool
    annual_gift_total_cents: int
    owner_name: str | None
    owner_email: str | None


def get_account(session: Session, name_or_id: str) -> AccountSummary | None:
    """Find one account by exact id, else exact name, else name substring. None if nothing matches.

    Resolution order is deliberate: an exact id or name wins before a looser substring match, so
    "Globex" never accidentally resolves to "Globex Holdings" when an exact "Globex" exists.
    """
    account = session.get(Account, name_or_id)
    if account is None:
        account = session.scalar(select(Account).where(Account.name.ilike(name_or_id)))
    if account is None:
        account = session.scalar(select(Account).where(Account.name.ilike(f"%{name_or_id}%")))
    if account is None:
        return None

    owner = session.get(Employee, account.owner_employee_id)
    return AccountSummary(
        id=account.id,
        name=account.name,
        industry=account.industry,
        is_government=account.is_government,
        annual_gift_total_cents=account.annual_gift_total,
        owner_name=owner.name if owner else None,
        owner_email=owner.email if owner else None,
    )
