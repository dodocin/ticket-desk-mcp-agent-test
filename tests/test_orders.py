"""Spec for lookup_order against the seeded sample activity."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.seed import generate
from ticketdesk.domain.orders import lookup_order


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "orders.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def test_lookup_assigned_order_by_id(session: Session) -> None:
    orders = lookup_order(session, order_id="ord_0002")
    assert len(orders) == 1
    order = orders[0]
    assert order.status == "assigned"
    assert order.approval_kind == "auto"
    assert len(order.seat_ids) == 2
    assert {g.name for g in order.guests} == {"Jordan Blake", "Taylor Reed"}


def test_lookup_reserved_order_by_account(session: Session) -> None:
    orders = lookup_order(session, account_name="Initech")
    assert len(orders) == 1
    order = orders[0]
    assert order.id == "ord_0001"
    assert order.status == "reserved"
    assert order.approved_by is not None  # manager-approved
    assert len(order.seat_ids) == 4
    assert order.guests == []


def test_unknown_order_returns_empty(session: Session) -> None:
    assert lookup_order(session, order_id="ord_9999") == []


def test_account_with_no_orders_returns_empty(session: Session) -> None:
    # Globex has a pending request but no order yet.
    assert lookup_order(session, account_name="Globex") == []
