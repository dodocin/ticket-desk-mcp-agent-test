"""M0 smoke tests: the package imports, config loads, and seed/reset create a DB file."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect

import ticketdesk
from ticketdesk.config import load_config
from ticketdesk.db.database import create_schema, drop_db, make_engine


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
