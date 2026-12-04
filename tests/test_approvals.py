"""Spec for list_pending_approvals against the seeded sample activity."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.seed import generate
from ticketdesk.domain.approvals import list_pending_approvals


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "appr.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def test_manager_sees_their_reports_pending(session: Session) -> None:
    # emp_005 (requester of req_0001) reports to emp_002.
    pending = list_pending_approvals(session, "emp_002")
    assert [p.request_id for p in pending] == ["req_0001"]
    item = pending[0]
    assert item.quantity == 4
    assert item.account_name == "Acme Corp"
    assert item.event_name  # resolved from parsed_json


def test_other_manager_sees_their_own(session: Session) -> None:
    pending = list_pending_approvals(session, "emp_003")
    assert [p.request_id for p in pending] == ["req_0002"]


def test_manager_with_nothing_pending(session: Session) -> None:
    assert list_pending_approvals(session, "emp_999") == []
