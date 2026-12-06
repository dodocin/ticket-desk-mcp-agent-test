"""The Ticket Desk MCP server (stdio).

Thin adapter: each tool opens a session, calls a domain function, and returns JSON-serializable
data. Business logic lives in ``ticketdesk.domain``, never here. The read tools never commit; the
two write tools (``reserve_tickets``, ``assign_guest``) require a single-use approval token and
refuse — without mutating — when it is missing or invalid.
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
from ticketdesk.domain.approval_tokens import ApprovalError
from ticketdesk.domain.approvals import list_pending_approvals as domain_list_pending_approvals
from ticketdesk.domain.events import EventSummary
from ticketdesk.domain.events import list_events as domain_list_events
from ticketdesk.domain.orders import lookup_order as domain_lookup_order
from ticketdesk.domain.writes import WriteError
from ticketdesk.domain.writes import assign_guests as domain_assign_guests
from ticketdesk.domain.writes import reserve_tickets as domain_reserve_tickets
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
        data = asdict(result)
        data["block_total_usd"] = round(result.block_total_cents / 100, 2)
        for seat in data["seats"]:
            seat["face_value_usd"] = round(seat["face_value_cents"] / 100, 2)
        return data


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


@server.tool()
def lookup_order(
    order_id: str | None = None, account_name: str | None = None
) -> list[dict[str, Any]]:
    """Look up ticket orders and their status.

    Args:
        order_id: a specific order id, e.g. "ord_0001" (returns that one order).
        account_name: a client account name or id (returns all of that account's orders).

    Provide one of the two. Each order includes its status, event, account, approver, the seats,
    and any assigned guests. Returns an empty list if nothing matches.
    """
    with mcp_run("lookup_order"):
        with session_factory(db_path())() as session:
            orders = domain_lookup_order(session, order_id=order_id, account_name=account_name)
        return [asdict(o) for o in orders]


@server.tool()
def list_pending_approvals(manager_id: str) -> list[dict[str, Any]]:
    """List requests awaiting a given manager's approval.

    Args:
        manager_id: the manager's employee id, e.g. "emp_002".

    Returns the manager's direct reports' requests that are in needs_approval, with requester,
    account, event, quantity, and the original request text.
    """
    with mcp_run("list_pending_approvals"):
        with session_factory(db_path())() as session:
            pending = domain_list_pending_approvals(session, manager_id)
        result: list[dict[str, Any]] = []
        for p in pending:
            row = asdict(p)
            row["created_at"] = p.created_at.isoformat()
            result.append(row)
        return result


# --- Write tools (approval-gated) ----------------------------------------------------------------
# Each requires a single-use token minted by the approval path. Without a valid token they refuse
# and change nothing, returning {"ok": false, "error": ...}. On success they commit and audit.


@server.tool()
def reserve_tickets(
    request_id: str, token: str, approved_by: str | None = None
) -> dict[str, Any]:
    """Reserve (hold) the seats for an approved request. Requires a valid approval token.

    Args:
        request_id: the request being fulfilled, e.g. "req_0003".
        token: the single-use approval token authorizing a reserve for this request. Minted by the
            approval step (auto-approve or a manager's approval). Without a valid one this refuses.
        approved_by: the approving manager's employee id, or omit for an auto-approved request.

    What and how many to reserve is taken from the request's stored resolution (account, event,
    tier, quantity), so it can't drift from what was approved. Returns the new order id, the seats
    held, and the block's total face value — or {"ok": false, "error": ...} if it refuses.
    """
    with mcp_run("reserve_tickets"), session_factory(db_path())() as session:
        try:
            result = domain_reserve_tickets(
                session,
                request_id=request_id,
                token=token,
                approved_by=approved_by,
                now=datetime.now(UTC),
            )
        except (ApprovalError, WriteError) as exc:
            session.rollback()
            return {"ok": False, "error": str(exc)}
        session.commit()
        data = asdict(result)
        data["ok"] = True
        data["block_total_usd"] = round(result.block_total_cents / 100, 2)
        return data


@server.tool()
def assign_guest(
    request_id: str, token: str, order_id: str, guests: list[dict[str, Any]]
) -> dict[str, Any]:
    """Assign a reserved order's held seats to named guests. Requires a valid approval token.

    Args:
        request_id: the request the order belongs to, e.g. "req_0003".
        token: the single-use approval token authorizing an assign for this request.
        order_id: the reserved order whose seats are being assigned, e.g. "ord_0001".
        guests: the guests, each {"name": str, "email": optional str}, matched to seats in order.
            There must not be more guests than held seats.

    Returns the order id, the seats, and how many guests were assigned — or
    {"ok": false, "error": ...} if it refuses.
    """
    with mcp_run("assign_guest"):
        pairs = [(g["name"], g.get("email")) for g in guests]
        with session_factory(db_path())() as session:
            try:
                result = domain_assign_guests(
                    session,
                    request_id=request_id,
                    token=token,
                    order_id=order_id,
                    guests=pairs,
                    now=datetime.now(UTC),
                )
            except (ApprovalError, WriteError) as exc:
                session.rollback()
                return {"ok": False, "error": str(exc)}
            session.commit()
            data = asdict(result)
            data["ok"] = True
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
