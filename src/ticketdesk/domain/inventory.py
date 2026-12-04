"""Inventory operations: the seat state machine and availability queries.

This is domain logic you (Doruk) implement. The signatures, types, and the behavior described in
each docstring are the spec; ``tests/test_inventory.py`` encodes it. Claude wrote the interface and
tests; the implementations below raise ``NotImplementedError`` until you fill them in.

The seat lifecycle:

    available  ──hold_seats──▶  held  ──assign_seats──▶  assigned
        ▲                        │
        └──────release_seats─────┘

Conventions:
- These functions mutate via the given ``session`` but do NOT commit; the caller owns the
  transaction (so several ops compose atomically).
- Mutating ops are all-or-nothing: validate every seat first, and if any check fails, raise and
  mutate nothing.
- ``tier=None`` means "any tier".
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Inventory, SeatStatus, SeatTier


class SeatStateError(Exception):
    """A seat is not in the state a transition requires (e.g. holding a non-available seat).

    Carries the offending seat ids so callers can report precisely.
    """

    def __init__(self, seat_ids: Sequence[str], message: str) -> None:
        self.seat_ids = list(seat_ids)
        super().__init__(f"{message}: {', '.join(self.seat_ids)}")


# --- Queries (used by the MCP read tools) --------------------------------------------------------


def available_seats(
    session: Session, event_id: str, tier: SeatTier | None = None
) -> list[Inventory]:
    """Return the available seats for ``event_id`` (optionally of ``tier``), ordered by seat id."""
    # Build a SELECT: seats for this event whose status is 'available'.
    stmt = select(Inventory).where(
        Inventory.event_id == event_id,
        Inventory.status == SeatStatus.available,
    )
    # Narrow to a tier only if the caller asked for one.
    if tier is not None:
        stmt = stmt.where(Inventory.tier == tier)
    stmt = stmt.order_by(Inventory.id)
    # scalars() gives the Inventory objects (not rows of tuples); list() materializes them.
    return list(session.scalars(stmt))


def count_available(session: Session, event_id: str, tier: SeatTier | None = None) -> int:
    """Return how many seats for ``event_id`` are ``available`` now (optionally of ``tier``)."""
    # The simplest correct thing: reuse the query above and count it.
    return len(available_seats(session, event_id, tier))


def find_block(
    session: Session, event_id: str, quantity: int, tier: SeatTier | None = None
) -> list[Inventory]:
    """Return ``quantity`` available seats for ``event_id`` (optionally of ``tier``).

    Returns the first ``quantity`` available seats ordered by seat id. If fewer than ``quantity``
    are available, returns an empty list (there is no block to offer). ``quantity`` is >= 1.
    """
    seats = available_seats(session, event_id, tier)
    if len(seats) < quantity:
        return []
    return seats[:quantity]


# --- State transitions (used by the write tools in M3) -------------------------------------------


def _seats_by_id(session: Session, seat_ids: Sequence[str]) -> dict[str, Inventory]:
    """Fetch the given seats in one query, keyed by id. Missing ids simply won't appear."""
    found = session.scalars(select(Inventory).where(Inventory.id.in_(seat_ids)))
    return {seat.id: seat for seat in found}


def hold_seats(session: Session, seat_ids: Sequence[str], order_id: str) -> None:
    """Move every seat in ``seat_ids`` from ``available`` to ``held`` and set ``order_id``.

    All-or-nothing: if any seat id does not exist or is not currently ``available``, raise
    ``SeatStateError`` with the offending ids and leave every seat unchanged.
    """
    seats = _seats_by_id(session, seat_ids)
    # Phase 1 — VALIDATE EVERYTHING FIRST. An offender is an id we didn't find, or one whose
    # status isn't 'available'. We collect them all before touching anything.
    offenders = [
        sid
        for sid in seat_ids
        if sid not in seats or seats[sid].status != SeatStatus.available
    ]
    if offenders:
        raise SeatStateError(offenders, "cannot hold seats that are missing or not available")
    # Phase 2 — only now do we mutate. Because phase 1 passed, this can't fail partway.
    for sid in seat_ids:
        seats[sid].status = SeatStatus.held
        seats[sid].order_id = order_id


def assign_seats(session: Session, seat_ids: Sequence[str]) -> None:
    """Move every seat in ``seat_ids`` from ``held`` to ``assigned``.

    All-or-nothing: if any seat id does not exist or is not currently ``held``, raise
    ``SeatStateError`` and leave every seat unchanged.
    """
    seats = _seats_by_id(session, seat_ids)
    offenders = [
        sid
        for sid in seat_ids
        if sid not in seats or seats[sid].status != SeatStatus.held
    ]
    if offenders:
        raise SeatStateError(offenders, "cannot assign seats that are not held")
    for sid in seat_ids:
        seats[sid].status = SeatStatus.assigned


def release_seats(session: Session, seat_ids: Sequence[str]) -> None:
    """Move every seat in ``seat_ids`` from ``held`` back to ``available`` and clear ``order_id``.

    Used when an approval expires or an order is cancelled. All-or-nothing: if any seat id does not
    exist or is not currently ``held``, raise ``SeatStateError`` and leave every seat unchanged.
    """
    seats = _seats_by_id(session, seat_ids)
    offenders = [
        sid
        for sid in seat_ids
        if sid not in seats or seats[sid].status != SeatStatus.held
    ]
    if offenders:
        raise SeatStateError(offenders, "cannot release seats that are not held")
    for sid in seat_ids:
        seats[sid].status = SeatStatus.available
        seats[sid].order_id = None
