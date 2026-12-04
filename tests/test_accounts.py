"""Spec for get_account resolution (id / exact name / substring)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Account, Employee
from ticketdesk.domain.accounts import get_account


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "acct.db"
    create_schema(path)
    with session_factory(path)() as s:
        s.add(Employee(id="emp_1", name="Dana Lopez", email="dana@suiteside.example",
                       team="Sales", manager_id=None, approval_limit=100_000))
        s.add(Account(id="acct_0007", name="Acme Corp", industry="Technology",
                      owner_employee_id="emp_1", is_government=False, annual_gift_total=125_000))
        s.add(Account(id="acct_0008", name="City of Harbor", industry="Government",
                      owner_employee_id="emp_1", is_government=True, annual_gift_total=0))
        s.commit()
        yield s


def test_lookup_by_id(session: Session) -> None:
    acct = get_account(session, "acct_0007")
    assert acct is not None
    assert acct.name == "Acme Corp"
    assert acct.annual_gift_total_cents == 125_000
    assert acct.owner_name == "Dana Lopez"


def test_lookup_by_exact_name_case_insensitive(session: Session) -> None:
    acct = get_account(session, "acme corp")
    assert acct is not None and acct.id == "acct_0007"


def test_lookup_by_substring(session: Session) -> None:
    acct = get_account(session, "harbor")
    assert acct is not None and acct.id == "acct_0008"
    assert acct.is_government is True


def test_not_found_returns_none(session: Session) -> None:
    assert get_account(session, "nonexistent") is None
