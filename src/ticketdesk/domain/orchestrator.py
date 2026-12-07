"""The pipeline spine: trigger -> intake -> rules -> branch -> allocate -> notify -> close.

This is the *source of truth* for how a request flows (CLAUDE.md: "n8n is a showcase over a Python
orchestrator, not the source of truth"). The FastAPI service and the n8n workflow are thin callers
of these functions; they add no logic of their own.

Why three entry points instead of one ``run()``: the ``needs_approval`` branch has to *pause* for a
human. ``submit_request`` walks a fresh request through intake, the rules, and the branch — and on
``needs_approval`` it parks the request and returns. A manager later resumes it with
``approve_request`` (or kills it with ``reject_request``). The auto-approve branch needs no human,
so ``submit_request`` fulfills it in one call.

Guardrail notes:

- Every write still goes through the token-gated ``domain.writes`` functions — the orchestrator
  mints the token and hands it straight to the write, so there is exactly one write path and the
  "no seat moves without a valid token" guarantee holds here too.
- ``approve_request`` re-runs the rules and refuses to fulfill a ``reject``. The annual-cap stop is
  non-waivable, so even a manager clicking "approve" on a request that has since tipped over the cap
  cannot push it through. Rules in code, judgment in the model — and not even a human overrides the
  one hard stop.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.orm import Session

from ticketdesk.db.models import (
    ApprovalAction,
    Request,
    RequestSource,
    RequestStatus,
    RunOutcome,
    RunStep,
)
from ticketdesk.domain.approval_tokens import mint_approval_token
from ticketdesk.domain.audit import record_audit
from ticketdesk.domain.rules import Decision, DecisionKind, evaluate_request
from ticketdesk.domain.writes import assign_guests, reserve_tickets
from ticketdesk.intake.schema import TicketRequest
from ticketdesk.intake.service import run_intake
from ticketdesk.metrics.runlog import record_run


@dataclass(frozen=True)
class NotifyEvent:
    """One thing worth telling the requester about. The notifier decides how to deliver it."""

    kind: str  # "rejected" | "pending_approval" | "fulfilled"
    request_id: str
    requester_email: str | None
    detail: str


# A notify sink. Default is a no-op; Step 4 wires a Mailpit sender without touching this module.
Notifier = Callable[[NotifyEvent], None]


@dataclass(frozen=True)
class OrchestratorResult:
    request_id: str
    status: RequestStatus
    decision: Decision | None  # None only when intake itself failed
    order_id: str | None = None
    seat_ids: list[str] = field(default_factory=list)


class OrchestratorError(Exception):
    """A resume (approve/reject) was asked for a request that is not in a state to allow it."""


def _notify(notifier: Notifier | None, event: NotifyEvent) -> None:
    if notifier is not None:
        notifier(event)


def submit_request(
    session: Session,
    *,
    raw_text: str,
    requester_email: str,
    source: RequestSource,
    now: datetime,
    client: object | None = None,
    notifier: Notifier | None = None,
) -> OrchestratorResult:
    """Run a fresh request through intake + rules, then branch.

    Auto-approve is fulfilled in this call. ``needs_approval`` is parked (status set, requester
    notified) and returned for a human to resume. ``reject`` is closed with its reason. Pass
    ``client`` to mock the model in tests; ``now`` is the decision clock.
    """
    intake = run_intake(
        session,
        raw_text=raw_text,
        requester_email=requester_email,
        source=source,
        client=client,
        now=now,
    )
    if intake.ticket is None:
        # Intake exhausted its retries; nothing to decide on.
        return OrchestratorResult(intake.request_id, intake.status, decision=None)

    request = session.get(Request, intake.request_id)
    assert request is not None  # just created by run_intake
    return _decide_and_route(
        session, request, intake.ticket, now=now, approved_by=None, notifier=notifier
    )


def approve_request(
    session: Session,
    *,
    request_id: str,
    approved_by: str,
    now: datetime,
    notifier: Notifier | None = None,
) -> OrchestratorResult:
    """A manager approves a parked request. Re-checks the rules and fulfills it.

    Refuses if the request is not awaiting approval, and refuses to fulfill a ``reject`` — the
    annual-cap stop is non-waivable even by a manager.
    """
    request, ticket = _load_parked(session, request_id)
    decision = evaluate_request(session, ticket, requester_email=request.requester_email, now=now)
    if decision.kind is DecisionKind.reject:
        raise OrchestratorError(
            f"cannot approve {request_id}: it is a hard reject ({_codes(decision)}) a manager "
            "cannot waive"
        )
    return _fulfill(session, request, ticket, decision, approved_by=approved_by, now=now,
                    notifier=notifier)


def reject_request(
    session: Session,
    *,
    request_id: str,
    rejected_by: str,
    now: datetime,
    reason: str | None = None,
    notifier: Notifier | None = None,
) -> OrchestratorResult:
    """A manager declines a parked request. No seats move; the decision is audited."""
    request, _ = _load_parked(session, request_id)
    request.status = RequestStatus.rejected
    record_audit(
        session,
        actor=rejected_by,
        action="reject_request",
        entity=request_id,
        after={"status": RequestStatus.rejected.value, "reason": reason},
        reason=reason or "declined by manager",
    )
    record_run(session, request_id=request_id, step=RunStep.rules, outcome=RunOutcome.ok,
               human_fixed=True)
    _notify(notifier, NotifyEvent("rejected", request_id, request.requester_email,
                                  reason or "declined by manager"))
    session.commit()  # the manager's decision must persist, like approve and submit do
    return OrchestratorResult(request_id, RequestStatus.rejected, decision=None)


# --- internals -----------------------------------------------------------------------------------


def _codes(decision: Decision) -> str:
    return ", ".join(r.code for r in decision.reasons)


def _load_parked(session: Session, request_id: str) -> tuple[Request, TicketRequest]:
    """Fetch a request that is awaiting approval, with its resolved ticket."""
    request = session.get(Request, request_id)
    if request is None:
        raise OrchestratorError(f"no such request {request_id}")
    if request.status is not RequestStatus.needs_approval:
        raise OrchestratorError(
            f"request {request_id} is {request.status.value}, not awaiting approval"
        )
    if not request.parsed_json:
        raise OrchestratorError(f"request {request_id} has no resolved ticket")
    return request, TicketRequest.model_validate(request.parsed_json)


def _decide_and_route(
    session: Session,
    request: Request,
    ticket: TicketRequest,
    *,
    now: datetime,
    approved_by: str | None,
    notifier: Notifier | None,
) -> OrchestratorResult:
    """Run the rules on a resolved request and take the matching branch."""
    start = time.perf_counter()
    decision = evaluate_request(session, ticket, requester_email=request.requester_email, now=now)
    record_run(session, request_id=request.id, step=RunStep.rules, outcome=RunOutcome.ok,
               latency_ms=int((time.perf_counter() - start) * 1000))

    if decision.kind is DecisionKind.reject:
        request.status = RequestStatus.rejected
        record_audit(session, actor="system:auto", action="reject_request", entity=request.id,
                     after={"decision": decision.as_dict()}, reason=_codes(decision))
        _notify(notifier, NotifyEvent("rejected", request.id, request.requester_email,
                                      _codes(decision)))
        session.commit()
        return OrchestratorResult(request.id, RequestStatus.rejected, decision)

    if decision.kind is DecisionKind.needs_approval:
        request.status = RequestStatus.needs_approval
        _notify(notifier, NotifyEvent("pending_approval", request.id, request.requester_email,
                                      _codes(decision)))
        session.commit()
        return OrchestratorResult(request.id, RequestStatus.needs_approval, decision)

    # auto_approve
    return _fulfill(session, request, ticket, decision, approved_by=approved_by, now=now,
                    notifier=notifier)


def _fulfill(
    session: Session,
    request: Request,
    ticket: TicketRequest,
    decision: Decision,
    *,
    approved_by: str | None,
    now: datetime,
    notifier: Notifier | None,
) -> OrchestratorResult:
    """Mint tokens and allocate: reserve the seats, and assign guests if any were named.

    The one write path for both branches. ``approved_by`` is ``None`` for auto-approve (the order is
    recorded as ``auto``) or a manager id for the manual path (recorded as ``manager``).
    """
    start = time.perf_counter()
    actor = approved_by or "system:auto"
    human = approved_by is not None

    reserve_token = mint_approval_token(
        session, request_id=request.id, action=ApprovalAction.reserve,
        params={"quantity": ticket.quantity}, created_by=actor, now=now,
    ).token
    reserved = reserve_tickets(
        session, request_id=request.id, token=reserve_token, approved_by=approved_by, now=now,
    )

    if ticket.guest_names:
        assign_token = mint_approval_token(
            session, request_id=request.id, action=ApprovalAction.assign,
            params={"guests": list(ticket.guest_names)}, created_by=actor, now=now,
        ).token
        assign_guests(
            session, request_id=request.id, token=assign_token, order_id=reserved.order_id,
            guests=[(name, None) for name in ticket.guest_names], now=now,
        )

    record_run(session, request_id=request.id, step=RunStep.allocate, outcome=RunOutcome.ok,
               latency_ms=int((time.perf_counter() - start) * 1000), human_fixed=human)
    # reserve/assign already moved request.status on this same object (allocated, then closed if
    # guests were assigned) — read it directly; a refresh would re-read the stale committed row.
    _notify(notifier, NotifyEvent("fulfilled", request.id, request.requester_email,
                                  f"order {reserved.order_id}"))
    record_run(session, request_id=request.id, step=RunStep.notify, outcome=RunOutcome.ok)
    session.commit()
    return OrchestratorResult(request.id, request.status, decision, reserved.order_id,
                              reserved.seat_ids)
