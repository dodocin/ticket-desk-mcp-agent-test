"""M0 smoke tests: the package imports, config loads, and seed/reset create a DB file."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import inspect, select

import ticketdesk
from ticketdesk.config import load_config
from ticketdesk.db.database import create_schema, drop_db, make_engine, session_factory
from ticketdesk.db.models import Event, EventCategory, Venue
from ticketdesk.db.seed import generate


def test_package_version() -> None:
    assert ticketdesk.__version__ == "0.0.0"


def test_config_defaults(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for var in ("CHEAP_MODEL", "STRONG_MODEL", "PROMPT_VERSION", "DB_PATH"):
        monkeypatch.delenv(var, raising=False)
    cfg = load_config()
    assert cfg.cheap_model
    assert cfg.strong_model
    assert cfg.cheap_model != cfg.strong_model


def test_schema_creates_all_tables(tmp_path: Path) -> None:
    path = tmp_path / "test.db"
    create_schema(path)
    assert path.exists()
    tables = set(inspect(make_engine(path)).get_table_names())
    expected = {
        "venues",
        "events",
        "inventory",
        "accounts",
        "employees",
        "requests",
        "orders",
        "order_guests",
        "compliance_rules",
        "approvals",
        "runs",
        "audit_log",
    }
    assert expected <= tables
    drop_db(path)
    assert not path.exists()


def test_seed_generator_counts(tmp_path: Path) -> None:
    path = tmp_path / "seed.db"
    create_schema(path)
    with session_factory(path)() as session:
        counts = generate(session)
    assert counts["venues"] == 6
    assert counts["events"] == 40
    assert 1400 <= counts["inventory"] <= 1600
    assert counts["accounts"] == 30
    assert counts["government_accounts"] == 3
    assert counts["employees"] == 25
    assert counts["compliance_rules"] == 5
    assert counts["requests"] == 4
    assert counts["orders"] == 2
    assert counts["pending_approvals"] == 2


def test_seed_is_reproducible_with_pinned_base_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SEED_BASE_DATE", "2026-12-01")

    def seed_and_snapshot(name: str) -> list[tuple[str, str, str]]:
        path = tmp_path / name
        create_schema(path)
        with session_factory(path)() as s:
            generate(s)
        with session_factory(path)() as s:
            return [
                (e.id, e.name, e.starts_at.isoformat())
                for e in s.scalars(select(Event).order_by(Event.id))
            ]

    assert seed_and_snapshot("a.db") == seed_and_snapshot("b.db")


def test_datetime_roundtrips_as_utc(tmp_path: Path) -> None:
    """A tz-aware local time survives the SQLite round-trip as a correct UTC instant."""
    path = tmp_path / "tz.db"
    create_schema(path)
    local = datetime(2027, 1, 10, 19, 0, tzinfo=ZoneInfo("America/Los_Angeles"))
    with session_factory(path)() as session:
        session.add(Venue(id="ven_x", name="X", city="LA", timezone="America/Los_Angeles"))
        session.add(
            Event(
                id="evt_x", venue_id="ven_x", name="N", starts_at=local,
                category=EventCategory.basketball,
            )
        )
        session.commit()
    with session_factory(path)() as session:
        event = session.get(Event, "evt_x")
        assert event is not None
        offset = event.starts_at.utcoffset()
        assert offset is not None and offset.total_seconds() == 0  # stored as UTC
        back = event.starts_at.astimezone(ZoneInfo("America/Los_Angeles"))
        assert (back.hour, back.minute) == (19, 0)  # correct local time preserved
