"""Event queries for the read tools: upcoming events with seat-availability counts.

Pure domain logic over a session. The MCP ``list_events`` tool is a thin adapter over this.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, contains_eager

from ticketdesk.db.models import Event, EventCategory, Inventory, SeatStatus, Venue


@dataclass(frozen=True)
class EventSummary:
    """A view of one event with its current availability, ready to show a human or a model."""

    id: str
    name: str
    venue: str
    city: str
    category: str
    starts_at_utc: datetime
    starts_at_local: str  # human-readable, in the venue's own timezone
    available_total: int
    available_by_tier: dict[str, int]


def list_events(
    session: Session,
    *,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    venue: str | None = None,
    city: str | None = None,
    category: EventCategory | None = None,
) -> list[EventSummary]:
    """Return events matching the filters, ordered by start time, with availability counts.

    ``date_from``/``date_to`` bound ``starts_at`` (tz-aware UTC). ``venue`` and ``city`` are
    case-insensitive substring matches on the venue name and its city. All filters are optional.
    """
    # Events + their venues in one query (contains_eager avoids an N+1 on venue access).
    stmt = select(Event).join(Event.venue).options(contains_eager(Event.venue))
    if date_from is not None:
        stmt = stmt.where(Event.starts_at >= date_from)
    if date_to is not None:
        stmt = stmt.where(Event.starts_at <= date_to)
    if venue is not None:
        stmt = stmt.where(Venue.name.ilike(f"%{venue}%"))
    if city is not None:
        stmt = stmt.where(Venue.city.ilike(f"%{city}%"))
    if category is not None:
        stmt = stmt.where(Event.category == category)
    stmt = stmt.order_by(Event.starts_at)

    events = list(session.scalars(stmt).unique())
    if not events:
        return []

    # One aggregation query: available seat counts per (event, tier).
    event_ids = [e.id for e in events]
    rows = session.execute(
        select(Inventory.event_id, Inventory.tier, func.count())
        .where(Inventory.status == SeatStatus.available, Inventory.event_id.in_(event_ids))
        .group_by(Inventory.event_id, Inventory.tier)
    ).all()
    by_event: dict[str, dict[str, int]] = {}
    for event_id, tier, count in rows:
        by_event.setdefault(event_id, {})[tier.value] = count

    summaries: list[EventSummary] = []
    for event in events:
        tiers = by_event.get(event.id, {})
        local = event.starts_at.astimezone(ZoneInfo(event.venue.timezone))
        summaries.append(
            EventSummary(
                id=event.id,
                name=event.name,
                venue=event.venue.name,
                city=event.venue.city,
                category=event.category.value,
                starts_at_utc=event.starts_at,
                starts_at_local=local.strftime("%Y-%m-%d %I:%M %p %Z"),
                available_total=sum(tiers.values()),
                available_by_tier=tiers,
            )
        )
    return summaries
