"""Intake pipeline: raw text -> extraction (with re-ask) -> resolution -> persisted Request.

Orchestration only — the steps live in extract/resolve. This owns the transaction, the retry/
escalation policy, and run logging. Model comes from config: cheap by default, escalating to the
strong model after two failed extraction attempts (max 2 retries, 3 attempts total).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

import anthropic
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.config import load_config
from ticketdesk.db.models import (
    Employee,
    Request,
    RequestSource,
    RequestStatus,
    RunOutcome,
    RunStep,
)
from ticketdesk.ids import new_id
from ticketdesk.intake.extract import extract_request
from ticketdesk.intake.resolve import resolve_request
from ticketdesk.intake.schema import TicketRequest
from ticketdesk.metrics.runlog import record_run

MAX_ATTEMPTS = 3  # initial + 2 retries
_RETRYABLE = (ValidationError, anthropic.APIError)


@dataclass(frozen=True)
class IntakeResult:
    request_id: str
    status: RequestStatus
    ticket: TicketRequest | None
    attempts: int
    model_used: str | None


def run_intake(
    session: Session,
    *,
    raw_text: str,
    requester_email: str,
    source: RequestSource,
    client: object | None = None,
    now: datetime | None = None,
) -> IntakeResult:
    """Run intake for one request and persist it. Pass ``client`` in tests to mock the model."""
    cfg = load_config()
    request_id = new_id("req")
    requester = session.scalar(select(Employee).where(Employee.email == requester_email))
    request_row = Request(
        id=request_id,
        raw_text=raw_text,
        source=source,
        requester_email=requester_email,
        requester_id=requester.id if requester else None,
        status=RequestStatus.received,
    )
    session.add(request_row)
    session.flush()

    # --- extraction with re-ask + escalation ---
    extraction = None
    feedback: str | None = None
    attempts = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        attempts = attempt
        model = cfg.strong_model if attempt == MAX_ATTEMPTS else cfg.cheap_model
        try:
            extraction = extract_request(raw_text, client=client, model=model, feedback=feedback)
        except _RETRYABLE as exc:
            feedback = f"{type(exc).__name__}: {exc}"
            outcome = RunOutcome.error if attempt == MAX_ATTEMPTS else RunOutcome.retry
            record_run(
                session, request_id=request_id, step=RunStep.intake_extract, model=model,
                prompt_version=cfg.prompt_version, outcome=outcome, error=feedback,
            )
            continue
        record_run(
            session, request_id=request_id, step=RunStep.intake_extract, model=extraction.model,
            prompt_version=extraction.prompt_version, input_tokens=extraction.input_tokens,
            output_tokens=extraction.output_tokens, cost_usd=extraction.cost_usd,
            latency_ms=extraction.latency_ms, outcome=RunOutcome.ok,
        )
        break

    if extraction is None:
        request_row.status = RequestStatus.failed
        session.commit()
        return IntakeResult(request_id, RequestStatus.failed, None, attempts, None)

    # --- resolution (pure code) ---
    start = time.perf_counter()
    ticket = resolve_request(session, extraction.request, now=now)
    record_run(
        session, request_id=request_id, step=RunStep.resolve, outcome=RunOutcome.ok,
        latency_ms=int((time.perf_counter() - start) * 1000),
    )

    request_row.parsed_json = ticket.model_dump()
    request_row.status = RequestStatus.parsed
    session.commit()
    return IntakeResult(request_id, RequestStatus.parsed, ticket, attempts, extraction.model)
