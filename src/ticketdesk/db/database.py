"""Low-level DB helpers shared by seed and reset."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from ticketdesk.config import load_config


def db_path() -> Path:
    return Path(load_config().db_path)


def create_empty_db(path: Path) -> None:
    """Create the SQLite file if it does not exist. (M0 placeholder for the real schema in M1.)"""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.close()


def drop_db(path: Path) -> None:
    path.unlink(missing_ok=True)
