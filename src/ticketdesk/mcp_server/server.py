"""The Ticket Desk MCP server (stdio).

Thin adapter: each tool opens a session, calls a domain function, and returns JSON-serializable
data. Business logic lives in ``ticketdesk.domain``, never here. M1 exposes read tools only;
approval-gated write tools arrive in M3.
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from mcp.server.mcpserver import MCPServer

from ticketdesk.db.database import db_path, session_factory
from ticketdesk.db.models import EventCategory, SeatTier
from ticketdesk.domain.accounts import get_account as domain_get_account
from ticketdesk.domain.allocation import check_allocation as domain_check_allocation
from ticketdesk.domain.events import EventSummary
from ticketdesk.domain.events import list_events as domain_list_events
from ticketdesk.metrics.runlog import mcp_run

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
    city: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """List upcoming events with seat-availability counts.

    Args:
        date_from: only events at/after this ISO date, e.g. "2026-12-10".
        date_to: only events at/before this ISO date.
        venue: case-insensitive substring of the venue name, e.g. "harbor".
        city: case-insensitive substring of the city, e.g. "chicago".
        category: one of basketball, hockey, baseball, concert, other.

    Returns a list of events (soonest first), each with its venue, start time (UTC and
    venue-local), total available seats, and a per-tier availability breakdown.
    """
    with mcp_run("list_events"):
        cat = EventCategory(category) if category else None
        with session_factory(db_path())() as session:
            summaries = domain_list_events(
                session,
                date_from=_parse_dt(date_from),
                date_to=_parse_dt(date_to),
                venue=venue,
                city=city,
                category=cat,
            )
        return [_summary_to_dict(s) for s in summaries]


@server.tool()
def check_allocation(
    event_id: str, quantity: int, tier: str | None = None
) -> dict[str, Any]:
    """Check whether a block of seats is available for an event, and offer specific seats.

    Args:
        event_id: the event id, e.g. "evt_0012".
        quantity: how many seats are needed (>= 1).
        tier: optional seat tier — one of courtside, lower_bowl, club, suite, upper_bowl.

    Returns the total available (for the tier if given), whether the request is fulfillable, and
    the specific block of seats offered.
    """
    with mcp_run("check_allocation"):
        seat_tier = SeatTier(tier) if tier else None
        with session_factory(db_path())() as session:
            result = domain_check_allocation(session, event_id, quantity, seat_tier)
        return asdict(result)


@server.tool()
def get_account(name_or_id: str) -> dict[str, Any]:
    """Look up a client account by name or id.

    Args:
        name_or_id: an account id (e.g. "acct_0007") or a name / partial name (e.g. "Acme").

    Returns the account's industry, whether it is a government account, its gift total so far this
    year, and the owning employee. If nothing matches, returns {"found": false}.
    """
    with mcp_run("get_account"):
        with session_factory(db_path())() as session:
            summary = domain_get_account(session, name_or_id)
        if summary is None:
            return {"found": False, "query": name_or_id}
        data = asdict(summary)
        data["found"] = True
        data["annual_gift_total_usd"] = round(summary.annual_gift_total_cents / 100, 2)
        return data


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
