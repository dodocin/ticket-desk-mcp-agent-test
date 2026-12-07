"""FastAPI service: a thin HTTP adapter over the domain layer — the n8n-facing front door.

Mirror image of the MCP server: the *same* domain functions, a different doorway. No business logic
lives here. Every endpoint opens a session, delegates to ``domain/``, and serializes the result.

The flow endpoints call the orchestrator, which is the source of truth:

    POST /intake                     -> submit_request (intake -> rules -> branch -> maybe fulfill)
    POST /requests/{id}/approve      -> approve_request (manager resumes a parked request)
    POST /requests/{id}/reject       -> reject_request
    POST /rules                      -> read-only: what the rules would decide for a stored request
    GET  /requests/{id}              -> status, orders, and the runs telemetry for a request

There is deliberately no ``/allocate`` endpoint. Allocation needs a minted, single-use token and
only ever happens *inside* the orchestrator (auto-approve or a manager approval). A bare allocate
endpoint would be a way to move seats around the token gate, so the manual trigger is ``approve``.

``get_db_path`` and ``get_client`` are FastAPI dependencies so tests can point at a temp DB and a
mocked model via ``app.dependency_overrides``; in production ``get_client`` returns ``None`` and the
intake step builds a real Anthropic client itself.
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from ticketdesk.api.approval_page import router as approval_router
from ticketdesk.api.deps import Clock, DbPath, ModelClient, NotifierDep
from ticketdesk.db.database import session_factory
from ticketdesk.db.models import Order, Request, RequestSource, Run
from ticketdesk.domain.approval_tokens import ApprovalError
from ticketdesk.domain.orchestrator import (
    OrchestratorError,
    OrchestratorResult,
    approve_request,
    reject_request,
    submit_request,
)
from ticketdesk.domain.rules import Decision, evaluate_request
from ticketdesk.domain.writes import WriteError
from ticketdesk.intake.schema import TicketRequest

# Domain errors that mean "the caller's request can't proceed" — surfaced as a clean 4xx, never a
# 500. ValidationError covers a stored request whose parsed_json isn't a valid resolved ticket.
_CONFLICT_ERRORS = (OrchestratorError, WriteError, ApprovalError)

# --- request / response models -------------------------------------------------------------------


class IntakeBody(BaseModel):
    raw_text: str
    requester_email: str
    source: RequestSource = RequestSource.form


class ApproveBody(BaseModel):
    approved_by: str


class RejectBody(BaseModel):
    rejected_by: str
    reason: str | None = None


class RulesBody(BaseModel):
    request_id: str


class DecisionOut(BaseModel):
    kind: str
    reasons: list[dict[str, str]]


class RequestOut(BaseModel):
    request_id: str
    status: str
    decision: DecisionOut | None = None
    order_id: str | None = None
    seat_ids: list[str] = Field(default_factory=list)


class OrderOut(BaseModel):
    order_id: str
    status: str
    approval_kind: str
    approved_by: str | None = None


class RunOut(BaseModel):
    step: str
    outcome: str
    cost_usd: float | None = None
    latency_ms: int | None = None
    human_fixed: bool = False


class RequestDetailOut(BaseModel):
    request_id: str
    status: str
    orders: list[OrderOut] = Field(default_factory=list)
    runs: list[RunOut] = Field(default_factory=list)


def _decision_out(decision: Decision) -> DecisionOut:
    return DecisionOut(
        kind=decision.kind.value,
        reasons=[{"code": r.code, "detail": r.detail} for r in decision.reasons],
    )


def _to_out(result: OrchestratorResult) -> RequestOut:
    return RequestOut(
        request_id=result.request_id,
        status=result.status.value,
        decision=_decision_out(result.decision) if result.decision is not None else None,
        order_id=result.order_id,
        seat_ids=result.seat_ids,
    )


def create_app() -> FastAPI:
    app = FastAPI(title="Ticket Desk Agent", version="0.1.0")
    app.include_router(approval_router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/intake", response_model=RequestOut)
    def intake(
        body: IntakeBody, path: DbPath, client: ModelClient, now: Clock, notifier: NotifierDep
    ) -> RequestOut:
        """Take in one request and run it through the orchestrator. Auto-approve fulfills now."""
        with session_factory(path)() as session:
            try:
                result = submit_request(
                    session,
                    raw_text=body.raw_text,
                    requester_email=body.requester_email,
                    source=body.source,
                    now=now,
                    client=client,
                    notifier=notifier,
                )
            except _CONFLICT_ERRORS as exc:  # e.g. auto-approve but no inventory to allocate
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _to_out(result)

    @app.post("/requests/{request_id}/approve", response_model=RequestOut)
    def approve(
        request_id: str, body: ApproveBody, path: DbPath, now: Clock, notifier: NotifierDep
    ) -> RequestOut:
        """A manager approves a parked request; the orchestrator allocates it."""
        with session_factory(path)() as session:
            try:
                result = approve_request(
                    session, request_id=request_id, approved_by=body.approved_by, now=now,
                    notifier=notifier,
                )
            except _CONFLICT_ERRORS as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            except ValidationError as exc:
                raise HTTPException(
                    status_code=422, detail="request has no valid resolved ticket to allocate"
                ) from exc
        return _to_out(result)

    @app.post("/requests/{request_id}/reject", response_model=RequestOut)
    def reject(
        request_id: str, body: RejectBody, path: DbPath, now: Clock, notifier: NotifierDep
    ) -> RequestOut:
        """A manager declines a parked request. No seats move."""
        with session_factory(path)() as session:
            try:
                result = reject_request(
                    session, request_id=request_id, rejected_by=body.rejected_by,
                    reason=body.reason, now=now, notifier=notifier,
                )
            except _CONFLICT_ERRORS as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        return _to_out(result)

    @app.post("/rules", response_model=DecisionOut)
    def rules(body: RulesBody, path: DbPath, now: Clock) -> DecisionOut:
        """Read-only: the decision the rules engine would reach for a stored request. No writes."""
        with session_factory(path)() as session:
            request = session.get(Request, body.request_id)
            if request is None or not request.parsed_json:
                raise HTTPException(
                    status_code=404, detail=f"no resolved request {body.request_id}"
                )
            ticket = TicketRequest.model_validate(request.parsed_json)
            decision = evaluate_request(
                session, ticket, requester_email=request.requester_email, now=now
            )
        return _decision_out(decision)

    @app.get("/requests/{request_id}", response_model=RequestDetailOut)
    def get_request(request_id: str, path: DbPath) -> RequestDetailOut:
        """Current status of a request, its orders, and the per-step runs telemetry."""
        with session_factory(path)() as session:
            request = session.get(Request, request_id)
            if request is None:
                raise HTTPException(status_code=404, detail=f"no such request {request_id}")
            orders = [
                OrderOut(
                    order_id=o.id, status=o.status.value, approval_kind=o.approval_kind.value,
                    approved_by=o.approved_by,
                )
                for o in session.scalars(select(Order).where(Order.request_id == request_id))
            ]
            runs = [
                RunOut(
                    step=r.step.value, outcome=r.outcome.value, cost_usd=r.cost_usd,
                    latency_ms=r.latency_ms, human_fixed=r.human_fixed,
                )
                for r in session.scalars(
                    select(Run).where(Run.request_id == request_id).order_by(Run.id)
                )
            ]
            return RequestDetailOut(
                request_id=request.id, status=request.status.value, orders=orders, runs=runs
            )

    return app


app = create_app()
