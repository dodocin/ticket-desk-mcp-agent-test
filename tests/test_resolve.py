"""Spec for intake resolution (difflib matching + ambiguity detection)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Account, Employee, Event, EventCategory, Venue
from ticketdesk.intake.resolve import resolve_request
from ticketdesk.intake.schema import ExtractedRequest

NOW = datetime(2026, 12, 1, tzinfo=UTC)
LA = ZoneInfo("America/Los_Angeles")


def _local(year: int, month: int, day: int) -> datetime:
    return datetime(year, month, day, 19, 0, tzinfo=LA).astimezone(UTC)


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "resolve.db"
    create_schema(path)
    with session_factory(path)() as s:
        s.add(Employee(id="emp_1", name="O", email="o@suiteside.example", team="S",
                       manager_id=None, approval_limit=100_000))
        s.add(Account(id="acct_1", name="Acme Corp", industry="Tech",
                      owner_employee_id="emp_1", is_government=False, annual_gift_total=0))
        s.add(Account(id="acct_2", name="Globex", industry="Energy",
                      owner_employee_id="emp_1", is_government=False, annual_gift_total=0))
        s.add(Venue(id="ven_1", name="Harbor Arena", city="Los Angeles", timezone=str(LA)))
        s.add(Event(id="evt_1", venue_id="ven_1", name="Los Angeles Condors vs Westport Monarchs",
                    starts_at=_local(2026, 12, 10), category=EventCategory.basketball))
        s.add(Event(id="evt_2", venue_id="ven_1", name="Los Angeles Condors vs Bay City Surge",
                    starts_at=_local(2026, 12, 17), category=EventCategory.basketball))
        s.add(Event(id="evt_3", venue_id="ven_1", name="Seattle Frost vs Lakeside Voyageurs",
                    starts_at=_local(2026, 12, 12), category=EventCategory.hockey))
        s.commit()
        yield s


def _extract(**kwargs: object) -> ExtractedRequest:
    kwargs.setdefault("event_query", "x")
    return ExtractedRequest(**kwargs)  # type: ignore[arg-type]


def test_account_exact_match(session: Session) -> None:
    req = resolve_request(session, _extract(account_name="Acme Corp"), now=NOW)
    assert req.resolved_account_id == "acct_1"


def test_account_fuzzy_match_survives_typo(session: Session) -> None:
    req = resolve_request(session, _extract(account_name="Acme Crop"), now=NOW)
    assert req.resolved_account_id == "acct_1"


def test_account_not_found_flags_ambiguity(session: Session) -> None:
    req = resolve_request(session, _extract(account_name="Zzzebra Holdings"), now=NOW)
    assert req.resolved_account_id is None
    assert any("Zzzebra" in a for a in req.ambiguities)


def test_event_clear_match(session: Session) -> None:
    req = resolve_request(
        session, _extract(event_query="Los Angeles Condors vs Westport Monarchs"), now=NOW
    )
    assert req.resolved_event_id == "evt_1"


def test_event_ambiguous_without_date(session: Session) -> None:
    req = resolve_request(session, _extract(event_query="the Condors game"), now=NOW)
    assert req.resolved_event_id is None  # two Condors games -> ambiguous
    assert any("ambiguous" in a.lower() for a in req.ambiguities)


def test_event_disambiguated_by_date(session: Session) -> None:
    req = resolve_request(
        session, _extract(event_query="the Condors game", date_hint="December 10"), now=NOW
    )
    assert req.resolved_event_id == "evt_1"


def test_event_by_category(session: Session) -> None:
    req = resolve_request(session, _extract(event_query="the hockey game"), now=NOW)
    assert req.resolved_event_id == "evt_3"  # only one hockey event


def test_carries_forward_model_ambiguities(session: Session) -> None:
    extracted = _extract(event_query="Los Angeles Condors vs Westport Monarchs",
                         ambiguities=["model flagged this"])
    req = resolve_request(session, extracted, now=NOW)
    assert "model flagged this" in req.ambiguities
