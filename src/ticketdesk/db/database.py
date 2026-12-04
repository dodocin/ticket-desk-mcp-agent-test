"""Engine/session setup and schema lifecycle, shared by seed, reset, and the adapters."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from ticketdesk.config import load_config
from ticketdesk.db.models import Base


def db_path() -> Path:
    return Path(load_config().db_path)


def make_engine(path: Path) -> Engine:
    return create_engine(f"sqlite:///{path}")


def create_schema(path: Path) -> None:
    """Create the SQLite file (if needed) and all tables. Idempotent."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(make_engine(path))


def drop_db(path: Path) -> None:
    path.unlink(missing_ok=True)


def session_factory(path: Path) -> sessionmaker[Session]:
    return sessionmaker(bind=make_engine(path), expire_on_commit=False)
