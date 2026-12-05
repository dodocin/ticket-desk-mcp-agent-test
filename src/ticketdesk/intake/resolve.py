"""Resolution: turn an ExtractedRequest's free-text names into real DB ids, deterministically.

No model here — pure code over the DB. It matches the account and event the text describes and fills
the ``resolved_*`` ids when it's confident. When it is *not* (nothing matches, or several things
match equally) it leaves the id empty and records an ambiguity. Those ambiguities are what later
route a request to manual approval instead of auto-approve.

Fuzzy matching uses the standard library's ``difflib`` (rapidfuzz would be the production upgrade).
"""

from __future__ import annotations

import difflib
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Account, Event
from ticketdesk.intake.schema import ExtractedRequest, TicketRequest

# Words that carry no matching signal in an event query.
_STOPWORDS = {
    "a", "an", "the", "for", "to", "on", "of", "vs", "game", "games", "match", "tickets",
    "ticket", "seats", "seat", "next", "this", "please", "get", "need", "some", "and", "at",
    "event", "night",
}
_ACCOUNT_CUTOFF = 0.6  # difflib ratio below which a name is not a candidate
_MARGIN = 0.15  # how much the best candidate must beat the runner-up to win outright
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july", "august",
         "september", "october", "november", "december"],
        start=1,
    )
}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _STOPWORDS]


# --- account resolution --------------------------------------------------------------------------


def _resolve_account(session: Session, name: str | None) -> tuple[str | None, list[str]]:
    if not name:
        return None, []
    accounts = list(session.scalars(select(Account)))

    # Exact (case-insensitive) name wins immediately.
    for account in accounts:
        if account.name.lower() == name.lower():
            return account.id, []

    # Otherwise rank by string similarity.
    def ratio(account: Account) -> float:
        return difflib.SequenceMatcher(None, name.lower(), account.name.lower()).ratio()

    scored = sorted(
        ((ratio(a), a) for a in accounts), key=lambda pair: pair[0], reverse=True
    )
    above = [(ratio, a) for ratio, a in scored if ratio >= _ACCOUNT_CUTOFF]
    if not above:
        return None, [f"No account matches '{name}'."]
    best_ratio, best = above[0]
    if len(above) == 1 or best_ratio - above[1][0] >= _MARGIN:
        return best.id, []
    names = ", ".join(a.name for _, a in above[:3])
    return None, [f"Account '{name}' is ambiguous; candidates: {names}."]


# --- date-hint interpretation --------------------------------------------------------------------


def _interpret_date_hint(hint: str | None, now: datetime) -> date | None:
    """Best-effort parse of a date phrase to a concrete date. None if we can't tell."""
    if not hint:
        return None
    text = hint.lower().strip()
    today = now.date()
    if "today" in text:
        return today
    if "tomorrow" in text:
        return today + timedelta(days=1)
    for i, weekday in enumerate(_WEEKDAYS):
        if weekday in text:
            delta = (i - today.weekday()) % 7
            return today + timedelta(days=delta or 7)  # the *next* such weekday
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    match = re.search(r"([a-z]+)\s+(\d{1,2})", text)  # "december 12" / "dec 12"
    if match:
        for name, number in _MONTHS.items():
            if name.startswith(match.group(1)):
                day = int(match.group(2))
                year = today.year + (1 if number < today.month else 0)
                try:
                    return date(year, number, day)
                except ValueError:
                    return None
    return None


# --- event resolution ----------------------------------------------------------------------------


def _event_score(query_tokens: list[str], event: Event) -> float:
    """Fraction of query tokens that appear in the event name or match its category."""
    if not query_tokens:
        return 0.0
    name_tokens = set(_tokens(event.name))
    category = event.category.value
    hits = sum(
        1 for t in query_tokens if t in name_tokens or t == category or t == category.rstrip("s")
    )
    return hits / len(query_tokens)


def _resolve_event(
    session: Session, query: str, date_hint: str | None, now: datetime
) -> tuple[str | None, list[str]]:
    events = list(session.scalars(select(Event).where(Event.starts_at >= now)))
    if not events:
        return None, [f"No upcoming event matches '{query}'."]

    # If the date hint resolves, prefer events on that venue-local date.
    target = _interpret_date_hint(date_hint, now)
    if target is not None:
        same_day = [
            e for e in events if e.starts_at.astimezone(ZoneInfo(e.venue.timezone)).date() == target
        ]
        if same_day:
            events = same_day

    query_tokens = _tokens(query)
    scored = sorted(
        ((_event_score(query_tokens, e), e) for e in events),
        key=lambda pair: pair[0],
        reverse=True,
    )
    above = [(score, e) for score, e in scored if score >= 0.5]
    if not above:
        return None, [f"No event clearly matches '{query}'."]
    best_score, best = above[0]
    if len(above) == 1 or best_score - above[1][0] >= _MARGIN:
        return best.id, []
    names = "; ".join(f"{e.name} ({e.id})" for _, e in above[:3])
    return None, [f"Event '{query}' is ambiguous; candidates: {names}."]


# --- public entry point --------------------------------------------------------------------------


def resolve_request(
    session: Session, extracted: ExtractedRequest, *, now: datetime | None = None
) -> TicketRequest:
    """Fill resolved ids and append ambiguities. Carries forward the model-flagged ambiguities."""
    now = now or datetime.now(UTC)
    req = TicketRequest.from_extracted(extracted)

    account_id, account_ambiguities = _resolve_account(session, extracted.account_name)
    event_id, event_ambiguities = _resolve_event(session, extracted.event_query, req.date_hint, now)

    req.resolved_account_id = account_id
    req.resolved_event_id = event_id
    req.ambiguities = [*req.ambiguities, *account_ambiguities, *event_ambiguities]
    return req
