"""Shared FastAPI dependencies.

These are the seams the tests reach through: ``app.dependency_overrides`` swaps them for a temp DB,
a mocked model, and a pinned clock. They live in their own module so both the JSON app and the
approval-page router depend on the *same* function objects (an override keys on identity).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends

from ticketdesk.db.database import db_path
from ticketdesk.domain.orchestrator import Notifier
from ticketdesk.notify import mailpit_notifier


def get_db_path() -> Path:
    """The SQLite file to serve. Overridden in tests to a temp DB."""
    return db_path()


def get_client() -> Any | None:
    """The model client for intake. ``None`` -> a real Anthropic client is built downstream.

    Overridden in tests with a fake exposing ``messages.parse`` so no real API call is made.
    """
    return None


def get_now() -> datetime:
    """The decision clock. Overridden in tests to pin the rules' timing checks."""
    return datetime.now(UTC)


def get_notifier() -> Notifier | None:
    """The notification sink. Defaults to Mailpit SMTP; overridden to ``None`` (silent) in tests."""
    return mailpit_notifier()


# Annotated form keeps the Depends() call out of the argument default (ruff B008).
DbPath = Annotated[Path, Depends(get_db_path)]
ModelClient = Annotated[Any, Depends(get_client)]
Clock = Annotated[datetime, Depends(get_now)]
NotifierDep = Annotated[Notifier | None, Depends(get_notifier)]
