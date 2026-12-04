"""Allocation check for the read tools: can we seat N guests at an event?"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from ticketdesk.db.models import SeatTier
from ticketdesk.domain.inventory import count_available, find_block


@dataclass(frozen=True)
class SeatOffer:
    id: str
    section: str
    row: str
    seat: str
    tier: str
    face_value_cents: int


@dataclass(frozen=True)
class AllocationResult:
    event_id: str
    requested: int
    tier: str | None
    available_total: int
    fulfillable: bool
    block_total_cents: int  # total face value of the offered block
    seats: list[SeatOffer]


def check_allocation(
    session: Session, event_id: str, quantity: int, tier: SeatTier | None = None
) -> AllocationResult:
    """Report whether ``quantity`` seats are available for an event, and offer a concrete block.

    ``fulfillable`` is True when at least ``quantity`` seats are available; ``seats`` then holds the
    specific block offered (empty when not fulfillable).
    """
    available_total = count_available(session, event_id, tier)
    block = find_block(session, event_id, quantity, tier)
    return AllocationResult(
        event_id=event_id,
        requested=quantity,
        tier=tier.value if tier else None,
        available_total=available_total,
        fulfillable=bool(block),
        block_total_cents=sum(s.face_value for s in block),
        seats=[
            SeatOffer(
                id=s.id,
                section=s.section,
                row=s.row,
                seat=s.seat,
                tier=s.tier.value,
                face_value_cents=s.face_value,
            )
            for s in block
        ],
    )
