"""The list_events MCP tool returns correct, JSON-serializable data from the seeded DB."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.seed import generate
from ticketdesk.mcp_server.server import list_events, server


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
