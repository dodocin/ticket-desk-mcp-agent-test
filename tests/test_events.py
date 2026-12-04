"""Spec for the list_events domain query (filters + availability counts)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import (
    Event,
    EventCategory,
    Inventory,
    SeatStatus,
    SeatTier,
    Venue,
)
from ticketdesk.domain.events import list_events


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "events.db"
    create_schema(path)
    with session_factory(path)() as s:
        s.add(Venue(id="ven_a", name="Harbor Arena", city="LA", timezone="America/Los_Angeles"))
        s.add(Venue(id="ven_b", name="Liberty Garden", city="NY", timezone="America/New_York"))
        s.add(
            Event(
                id="evt_a", venue_id="ven_a", name="LA Condors vs Bay City Surge",
                starts_at=datetime(2027, 1, 10, 3, 0, tzinfo=UTC),
                category=EventCategory.basketball,
            )
        )
        s.add(
            Event(
                id="evt_b", venue_id="ven_b", name="Neon Harbor",
                starts_at=datetime(2027, 2, 1, 0, 0, tzinfo=UTC), category=EventCategory.concert,
            )
        )
        # evt_a: 3 lower_bowl available + 1 held (excluded from counts).
        for i in range(1, 4):
            s.add(Inventory(id=f"a_lb{i}", event_id="evt_a", section="LB", row="5", seat=str(i),
                            tier=SeatTier.lower_bowl, face_value=35_000))
        s.add(Inventory(id="a_lb_held", event_id="evt_a", section="LB", row="5", seat="9",
                        tier=SeatTier.lower_bowl, face_value=35_000, status=SeatStatus.held))
        # evt_b: 2 courtside available.
        for i in range(1, 3):
            s.add(Inventory(id=f"b_cs{i}", event_id="evt_b", section="CS", row="1", seat=str(i),
                            tier=SeatTier.courtside, face_value=150_000))
        s.commit()
        yield s


def test_lists_all_ordered_by_start(session: Session) -> None:
    events = list_events(session)
    assert [e.id for e in events] == ["evt_a", "evt_b"]


def test_availability_counts_exclude_non_available(session: Session) -> None:
    evt_a = list_events(session)[0]
    assert evt_a.available_total == 3  # the held seat is not counted
    assert evt_a.available_by_tier == {"lower_bowl": 3}


def test_filter_by_category(session: Session) -> None:
    events = list_events(session, category=EventCategory.basketball)
    assert [e.id for e in events] == ["evt_a"]


def test_filter_by_venue_substring(session: Session) -> None:
    events = list_events(session, venue="liberty")
    assert [e.id for e in events] == ["evt_b"]


def test_filter_by_city(session: Session) -> None:
    events = list_events(session, city="LA")
    assert [e.id for e in events] == ["evt_a"]


def test_filter_by_date_from(session: Session) -> None:
    events = list_events(session, date_from=datetime(2027, 1, 15, tzinfo=UTC))
    assert [e.id for e in events] == ["evt_b"]


def test_local_time_rendered_in_venue_zone(session: Session) -> None:
    # evt_a is 03:00 UTC -> 7:00 PM previous day in Los Angeles.
    evt_a = list_events(session)[0]
    assert "07:00 PM" in evt_a.starts_at_local
