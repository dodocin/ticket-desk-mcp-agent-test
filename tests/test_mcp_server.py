"""The list_events MCP tool returns correct, JSON-serializable data from the seeded DB."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import func, select

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import Run, RunStep
from ticketdesk.db.seed import generate
from ticketdesk.mcp_server.server import (
    check_allocation,
    get_account,
    list_events,
    list_pending_approvals,
    lookup_order,
    server,
)


def _seed_to(path: Path) -> None:
    create_schema(path)
    with session_factory(path)() as session:
        generate(session)


def test_tool_lists_all_events(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    events = list_events()
    assert len(events) == 40
    first = events[0]
    expected_keys = {
        "id", "name", "venue", "starts_at_local", "available_total", "available_by_tier",
    }
    assert expected_keys <= set(first)
    assert isinstance(first["available_total"], int)


def test_tool_category_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    basketball = list_events(category="basketball")
    assert basketball  # at least one
    assert all(e["category"] == "basketball" for e in basketball)


def test_tool_rejects_unknown_category(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    with pytest.raises(ValueError):
        list_events(category="quidditch")


def test_example_prompts_registered() -> None:
    prompts = asyncio.run(server.list_prompts())
    names = {p.name for p in prompts}
    assert {"upcoming_basketball", "events_at_venue", "premium_availability"} <= names


def test_get_account_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    acct = get_account("Acme")
    assert acct["found"] is True
    assert "annual_gift_total_usd" in acct

    missing = get_account("No Such Client")
    assert missing["found"] is False


def test_check_allocation_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    # Every seeded event has 38 fresh seats, so 4 courtside is fulfillable.
    result = check_allocation("evt_0001", 4, tier="courtside")
    assert result["fulfillable"] is True
    assert len(result["seats"]) == 4

    too_many = check_allocation("evt_0001", 999)
    assert too_many["fulfillable"] is False


def test_lookup_order_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    orders = lookup_order(order_id="ord_0002")
    assert len(orders) == 1
    assert orders[0]["status"] == "assigned"
    assert len(orders[0]["guests"]) == 2

    assert lookup_order(order_id="ord_9999") == []


def test_list_pending_approvals_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    pending = list_pending_approvals("emp_002")
    assert [p["request_id"] for p in pending] == ["req_0001"]
    assert isinstance(pending[0]["created_at"], str)  # serialized


def test_tool_calls_are_logged_to_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "mcp.db"
    monkeypatch.setenv("DB_PATH", str(path))
    _seed_to(path)

    list_events()
    get_account("Acme")

    with session_factory(path)() as session:
        count = session.scalar(
            select(func.count()).select_from(Run).where(Run.step == RunStep.mcp_query)
        )
    assert count == 2
