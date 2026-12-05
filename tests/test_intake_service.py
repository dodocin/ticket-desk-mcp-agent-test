"""Spec for the intake pipeline: extraction (mocked) + resolution + persistence + run logging."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ticketdesk.config import load_config
from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import (
    Account,
    Employee,
    Event,
    EventCategory,
    Request,
    RequestSource,
    RequestStatus,
    Run,
    RunOutcome,
    RunStep,
    Venue,
)
from ticketdesk.intake.schema import ExtractedRequest
from ticketdesk.intake.service import run_intake

NOW = datetime(2026, 12, 1, tzinfo=UTC)
LA = ZoneInfo("America/Los_Angeles")
REQUESTER = "ethan.santos@suiteside.example"


def _usage(inp: int, out: int) -> Any:
    return SimpleNamespace(input_tokens=inp, output_tokens=out)


class _FakeMessages:
    def __init__(self, behaviors: list[tuple[str, Any, Any]]) -> None:
        self.behaviors = behaviors
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        kind, payload, usage = self.behaviors[len(self.calls) - 1]
        if kind == "raise":
            raise payload
        return SimpleNamespace(parsed_output=payload, usage=usage)


class _FakeClient:
    def __init__(self, behaviors: list[tuple[str, Any, Any]]) -> None:
        self.messages = _FakeMessages(behaviors)


def _validation_error() -> ValidationError:
    try:
        ExtractedRequest(event_query="x", quantity=0)  # ge=1 violation
    except ValidationError as exc:
        return exc
    raise AssertionError("expected a ValidationError")


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "svc.db"
    create_schema(path)
    with session_factory(path)() as s:
        s.add(Employee(id="emp_5", name="Ethan Santos", email=REQUESTER, team="Sales",
                       manager_id=None, approval_limit=100_000))
        s.add(Account(id="acct_1", name="Acme Corp", industry="Tech",
                      owner_employee_id="emp_5", is_government=False, annual_gift_total=0))
        s.add(Venue(id="ven_1", name="Harbor Arena", city="Los Angeles", timezone=str(LA)))
        s.add(Event(id="evt_1", venue_id="ven_1", name="Los Angeles Condors vs Westport Monarchs",
                    starts_at=datetime(2026, 12, 10, 19, 0, tzinfo=LA).astimezone(UTC),
                    category=EventCategory.basketball))
        s.commit()
        yield s


def _good_extraction() -> ExtractedRequest:
    return ExtractedRequest(
        event_query="Los Angeles Condors vs Westport Monarchs", quantity=4, account_name="Acme Corp"
    )


def _count_runs(session: Session, step: RunStep, outcome: RunOutcome) -> int:
    return session.scalar(
        select(func.count()).select_from(Run).where(Run.step == step, Run.outcome == outcome)
    ) or 0


def test_happy_path_parses_and_resolves(session: Session) -> None:
    client = _FakeClient([("ok", _good_extraction(), _usage(100, 20))])
    result = run_intake(
        session, raw_text="4 for Acme at the Condors game",
        requester_email=REQUESTER, source=RequestSource.email, client=client, now=NOW,
    )
    assert result.status == RequestStatus.parsed
    assert result.attempts == 1
    assert result.ticket is not None
    assert result.ticket.resolved_account_id == "acct_1"
    assert result.ticket.resolved_event_id == "evt_1"

    row = session.get(Request, result.request_id)
    assert row is not None
    assert row.status == RequestStatus.parsed
    assert row.requester_id == "emp_5"
    assert row.parsed_json is not None
    assert _count_runs(session, RunStep.intake_extract, RunOutcome.ok) == 1
    assert _count_runs(session, RunStep.resolve, RunOutcome.ok) == 1


def test_escalates_to_strong_model_after_two_failures(session: Session) -> None:
    verr = _validation_error()
    client = _FakeClient([
        ("raise", verr, None),
        ("raise", verr, None),
        ("ok", _good_extraction(), _usage(50, 10)),
    ])
    result = run_intake(
        session, raw_text="4 for Acme", requester_email=REQUESTER,
        source=RequestSource.email, client=client, now=NOW,
    )
    assert result.status == RequestStatus.parsed
    assert result.attempts == 3
    assert result.model_used == load_config().strong_model
    # The third call used the strong model.
    assert client.messages.calls[2]["model"] == load_config().strong_model
    assert _count_runs(session, RunStep.intake_extract, RunOutcome.retry) == 2
    assert _count_runs(session, RunStep.intake_extract, RunOutcome.ok) == 1


def test_total_failure_marks_request_failed(session: Session) -> None:
    verr = _validation_error()
    client = _FakeClient([("raise", verr, None)] * 3)
    result = run_intake(
        session, raw_text="garbled", requester_email=REQUESTER,
        source=RequestSource.email, client=client, now=NOW,
    )
    assert result.status == RequestStatus.failed
    assert result.ticket is None
    assert _count_runs(session, RunStep.intake_extract, RunOutcome.retry) == 2
    assert _count_runs(session, RunStep.intake_extract, RunOutcome.error) == 1
    assert _count_runs(session, RunStep.resolve, RunOutcome.ok) == 0
