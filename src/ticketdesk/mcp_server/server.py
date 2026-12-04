"""The Ticket Desk MCP server (stdio).

Thin adapter: each tool opens a session, calls a domain function, and returns JSON-serializable
data. Business logic lives in ``ticketdesk.domain``, never here. M1 exposes read tools only;
approval-gated write tools arrive in M3.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer

from ticketdesk.db.database import db_path, session_factory
from ticketdesk.db.models import EventCategory
from ticketdesk.domain.events import EventSummary
from ticketdesk.domain.events import list_events as domain_list_events

server = MCPServer(
    name="ticketdesk",
    instructions=(
        "Tools for Suiteside Hospitality's corporate-ticket desk (a fictional demo, synthetic "
        "data). Use these to answer questions about events and seat availability."
    ),
)


def _parse_dt(value: str | None) -> datetime | None:
    """Parse an ISO date/datetime string into a tz-aware UTC datetime (naive is treated as UTC)."""
    if value is None:
        return None
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _summary_to_dict(summary: EventSummary) -> dict[str, Any]:
    return {
        "id": summary.id,
        "name": summary.name,
        "venue": summary.venue,
        "city": summary.city,
        "category": summary.category,
        "starts_at_utc": summary.starts_at_utc.isoformat(),
        "starts_at_local": summary.starts_at_local,
        "available_total": summary.available_total,
        "available_by_tier": summary.available_by_tier,
    }


@server.tool()
def list_events(
    date_from: str | None = None,
    date_to: str | None = None,
    venue: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """List upcoming events with seat-availability counts.

    Args:
        date_from: only events at/after this ISO date, e.g. "2026-12-10".
        date_to: only events at/before this ISO date.
        venue: case-insensitive substring of the venue name, e.g. "harbor".
        category: one of basketball, hockey, baseball, concert, other.

    Returns a list of events (soonest first), each with its venue, start time (UTC and
    venue-local), total available seats, and a per-tier availability breakdown.
    """
    cat = EventCategory(category) if category else None
    with session_factory(db_path())() as session:
        summaries = domain_list_events(
            session,
            date_from=_parse_dt(date_from),
            date_to=_parse_dt(date_to),
            venue=venue,
            category=cat,
        )
    return [_summary_to_dict(s) for s in summaries]


# --- Example prompts -----------------------------------------------------------------------------
# These are starter questions, not tools. They show up in a client's / Inspector's "Prompts" tab so
# a user can see what this desk can answer. An LLM client turns the natural language into the right
# tool call; phrasing uses relative dates so the examples never go stale.


@server.prompt(title="Upcoming basketball")
def upcoming_basketball() -> str:
    """Example: find basketball games soon, with availability."""
    return "What basketball games are coming up in the next two weeks, and how many seats are left?"


@server.prompt(title="What's on at a venue")
def events_at_venue() -> str:
    """Example: list a specific venue's upcoming events."""
    return "What events are scheduled at Harbor Arena, soonest first?"


@server.prompt(title="Premium seats still open")
def premium_availability() -> str:
    """Example: find events that still have premium inventory."""
    return "Which upcoming events still have courtside or suite seats available?"
