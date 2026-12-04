"""Spec for check_allocation (fulfillable + offered block)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Event, EventCategory, Inventory, SeatStatus, SeatTier, Venue
from ticketdesk.domain.allocation import check_allocation

EVENT_ID = "evt_test"


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "alloc.db"
    create_schema(path)
    with session_factory(path)() as s:
        s.add(Venue(id="ven_1", name="V", city="C", timezone="UTC"))
        s.add(Event(id=EVENT_ID, venue_id="ven_1", name="E",
                    starts_at=datetime(2027, 1, 1, tzinfo=UTC), category=EventCategory.basketball))
        # 2 courtside available, 1 lower_bowl available, 1 lower_bowl held.
        s.add(Inventory(id="c1", event_id=EVENT_ID, section="CS", row="1", seat="1",
                        tier=SeatTier.courtside, face_value=150_000))
        s.add(Inventory(id="c2", event_id=EVENT_ID, section="CS", row="1", seat="2",
                        tier=SeatTier.courtside, face_value=150_000))
        s.add(Inventory(id="l1", event_id=EVENT_ID, section="LB", row="5", seat="1",
                        tier=SeatTier.lower_bowl, face_value=35_000))
        s.add(Inventory(id="l2", event_id=EVENT_ID, section="LB", row="5", seat="2",
                        tier=SeatTier.lower_bowl, face_value=35_000, status=SeatStatus.held))
        s.commit()
        yield s


def test_fulfillable_returns_block(session: Session) -> None:
    result = check_allocation(session, EVENT_ID, 2, SeatTier.courtside)
    assert result.fulfillable is True
    assert result.available_total == 2
    assert [s.id for s in result.seats] == ["c1", "c2"]
    assert result.seats[0].face_value_cents == 150_000
    assert result.block_total_cents == 300_000  # 2 courtside @ $1,500


def test_not_enough_is_not_fulfillable(session: Session) -> None:
    result = check_allocation(session, EVENT_ID, 2, SeatTier.lower_bowl)
    assert result.available_total == 1  # the held seat is excluded
    assert result.fulfillable is False
    assert result.seats == []


def test_any_tier(session: Session) -> None:
    result = check_allocation(session, EVENT_ID, 3)
    assert result.available_total == 3  # 2 courtside + 1 lower_bowl available
    assert result.fulfillable is True
    assert len(result.seats) == 3
