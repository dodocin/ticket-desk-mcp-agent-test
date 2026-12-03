"""M0 smoke tests: the package imports, config loads, and seed/reset create a DB file."""

from __future__ import annotations

from pathlib import Path

import ticketdesk
from ticketdesk.config import load_config
from ticketdesk.db.database import create_empty_db, drop_db


def test_package_version() -> None:
    assert ticketdesk.__version__ == "0.0.0"


def test_config_defaults(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    for var in ("CHEAP_MODEL", "STRONG_MODEL", "PROMPT_VERSION", "DB_PATH"):
        monkeypatch.delenv(var, raising=False)
    cfg = load_config()
    assert cfg.cheap_model
    assert cfg.strong_model
    assert cfg.cheap_model != cfg.strong_model


def test_seed_and_reset_create_db(tmp_path: Path) -> None:
    path = tmp_path / "test.db"
    create_empty_db(path)
    assert path.exists()
    drop_db(path)
    assert not path.exists()
