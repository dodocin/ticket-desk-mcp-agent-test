"""Spec for the inventory state machine and availability queries.

These tests define the behavior Doruk implements in ``ticketdesk.domain.inventory``. They build a
tiny fixture (one venue, one event, a handful of seats in known tiers) rather than the full seed.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Event, EventCategory, Inventory, SeatStatus, SeatTier, Venue
from ticketdesk.domain import inventory as inv

EVENT_ID = "evt_test"


def _seat(seat_id: str, tier: SeatTier, status: SeatStatus = SeatStatus.available) -> Inventory:
    return Inventory(
        id=seat_id, event_id=EVENT_ID, section="S", row="1", seat=seat_id[-1],
        tier=tier, face_value=10_000, status=status,
    )


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "inv.db"
    create_schema(path)
    with session_factory(path)() as s:
        s.add(Venue(id="ven_test", name="V", city="C", timezone="UTC"))
        s.add(
            Event(
                id=EVENT_ID, venue_id="ven_test", name="E",
                starts_at=datetime(2027, 1, 1, 19, 0, tzinfo=UTC),
                category=EventCategory.basketball,
            )
        )
        # 3 lower_bowl available, 2 courtside available.
        s.add_all([_seat(f"seat_lb{i}", SeatTier.lower_bowl) for i in range(1, 4)])
        s.add_all([_seat(f"seat_cs{i}", SeatTier.courtside) for i in range(1, 3)])
        s.commit()
        yield s


def _status(session: Session, seat_id: str) -> SeatStatus:
    seat = session.get(Inventory, seat_id)
    assert seat is not None
    return seat.status


# --- Queries -------------------------------------------------------------------------------------


def test_count_available_total_and_by_tier(session: Session) -> None:
    assert inv.count_available(session, EVENT_ID) == 5
    assert inv.count_available(session, EVENT_ID, SeatTier.lower_bowl) == 3
    assert inv.count_available(session, EVENT_ID, SeatTier.courtside) == 2
    assert inv.count_available(session, EVENT_ID, SeatTier.suite) == 0


def test_count_available_ignores_non_available(session: Session) -> None:
    inv.hold_seats(session, ["seat_lb1"], order_id="ord_1")
    assert inv.count_available(session, EVENT_ID) == 4
    assert inv.count_available(session, EVENT_ID, SeatTier.lower_bowl) == 2


def test_available_seats_ordered(session: Session) -> None:
    seats = inv.available_seats(session, EVENT_ID, SeatTier.lower_bowl)
    assert [s.id for s in seats] == ["seat_lb1", "seat_lb2", "seat_lb3"]


def test_find_block_enough(session: Session) -> None:
    block = inv.find_block(session, EVENT_ID, 2, SeatTier.lower_bowl)
    assert [s.id for s in block] == ["seat_lb1", "seat_lb2"]


def test_find_block_not_enough_returns_empty(session: Session) -> None:
    assert inv.find_block(session, EVENT_ID, 3, SeatTier.courtside) == []


# --- hold ----------------------------------------------------------------------------------------


def test_hold_marks_held_and_sets_order(session: Session) -> None:
    inv.hold_seats(session, ["seat_lb1", "seat_lb2"], order_id="ord_1")
    assert _status(session, "seat_lb1") == SeatStatus.held
    assert _status(session, "seat_lb2") == SeatStatus.held
    assert session.get(Inventory, "seat_lb1").order_id == "ord_1"  # type: ignore[union-attr]


def test_hold_is_atomic_on_conflict(session: Session) -> None:
    inv.hold_seats(session, ["seat_lb1"], order_id="ord_1")
    # seat_lb1 already held -> the whole second hold must fail and change nothing.
    with pytest.raises(inv.SeatStateError) as exc:
        inv.hold_seats(session, ["seat_lb2", "seat_lb1"], order_id="ord_2")
    assert "seat_lb1" in exc.value.seat_ids
    assert _status(session, "seat_lb2") == SeatStatus.available  # untouched


def test_hold_unknown_seat_raises(session: Session) -> None:
    with pytest.raises(inv.SeatStateError):
        inv.hold_seats(session, ["seat_nope"], order_id="ord_1")


# --- assign --------------------------------------------------------------------------------------


def test_assign_requires_held(session: Session) -> None:
    inv.hold_seats(session, ["seat_lb1"], order_id="ord_1")
    inv.assign_seats(session, ["seat_lb1"])
    assert _status(session, "seat_lb1") == SeatStatus.assigned


def test_assign_available_seat_raises_and_is_atomic(session: Session) -> None:
    inv.hold_seats(session, ["seat_lb1"], order_id="ord_1")
    # seat_lb2 is available, not held -> assign of the pair must fail and change nothing.
    with pytest.raises(inv.SeatStateError):
        inv.assign_seats(session, ["seat_lb1", "seat_lb2"])
    assert _status(session, "seat_lb1") == SeatStatus.held  # untouched


# --- release -------------------------------------------------------------------------------------


def test_release_returns_to_available_and_clears_order(session: Session) -> None:
    inv.hold_seats(session, ["seat_lb1"], order_id="ord_1")
    inv.release_seats(session, ["seat_lb1"])
    assert _status(session, "seat_lb1") == SeatStatus.available
    assert session.get(Inventory, "seat_lb1").order_id is None  # type: ignore[union-attr]


def test_release_non_held_raises(session: Session) -> None:
    with pytest.raises(inv.SeatStateError):
        inv.release_seats(session, ["seat_lb1"])  # still available, not held
