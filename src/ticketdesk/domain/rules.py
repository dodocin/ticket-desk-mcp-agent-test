"""The compliance rules engine — deterministic Python, the core guardrail.

This is where "rules in code, judgment in the model" is made real. The LLM upstream only extracted
fields and (over-)flagged ambiguity; nothing it said can change the outcome here. Given a *resolved*
request and the facts around it (the account's year-to-date gifting, the requester's approval limit,
the event's timing, the seat tier's face value), this returns one of three decisions plus the
machine-readable reasons behind it:

    auto_approve    — safe to mint a token and allocate without a human.
    needs_approval  — a human must look (risky but a manager *can* say yes).
    reject          — a hard stop a manager cannot waive (the annual gift cap).

Design choices worth knowing:

- **Two layers.** ``decide()`` is a *pure function* over plain values (no DB, no clock) so every
  rule is trivial to unit-test in isolation. ``evaluate_request()`` is the thin wrapper that reads
  the facts out of the DB and calls ``decide()``. This mirrors the intake split (pure resolve +
  session wrapper) and is why the rule tests need no database.
- **Gate on structured state, never the model's ``ambiguities``.** The M2 eval measured a 100%
  false-flag rate — the model flags every request, clean ones included (see ``evals/NOTES.md``). So
  "the ambiguities list is empty" would auto-approve nothing. We read resolution *state* instead:
  are the ids filled, is the quantity present, is the tier known.
- **Limits are data, not constants.** They live in the ``compliance_rules`` table (seeded) and are
  loaded here, so a policy change is a data change, and the ERD's ``COMPLIANCE_RULES`` table is
  actually used.
- **Reject dominates, but only when provable.** A reject needs a computable gift value (quantity ×
  tier face) and a known account; if either is missing the request is unresolved, which is a
  *needs_approval* triage, not a reject. Unknown account/event is triage, never a rejection.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Account, ComplianceRule, Employee, Event, Inventory, RuleKind
from ticketdesk.intake.schema import TicketRequest


class DecisionKind(enum.StrEnum):
    auto_approve = "auto_approve"
    needs_approval = "needs_approval"
    reject = "reject"


@dataclass(frozen=True)
class Reason:
    """One triggered rule: a stable ``code`` (for assertions/metrics) + a human ``detail``."""

    code: str
    detail: str


@dataclass(frozen=True)
class Decision:
    kind: DecisionKind
    reasons: list[Reason] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        """JSON-friendly form for the API / MCP adapters."""
        return {
            "kind": self.kind.value,
            "reasons": [{"code": r.code, "detail": r.detail} for r in self.reasons],
        }


@dataclass(frozen=True)
class RuleLimits:
    """The tunable thresholds, loaded from the ``compliance_rules`` table."""

    per_guest_cents: int
    annual_cents: int
    min_lead_hours: int
    government_manual: bool
    same_day_manual: bool


# Fallback values if a rule row is missing — identical to the seeded policy.
DEFAULT_LIMITS = RuleLimits(
    per_guest_cents=50_000,
    annual_cents=2_000_000,
    min_lead_hours=48,
    government_manual=True,
    same_day_manual=True,
)


def load_rule_limits(session: Session) -> RuleLimits:
    """Read the active policy from the DB. Missing rows fall back to ``DEFAULT_LIMITS``."""
    params = {r.kind: r.params_json for r in session.scalars(select(ComplianceRule))}
    return RuleLimits(
        per_guest_cents=int(
            params.get(RuleKind.per_guest_gift_limit, {}).get(
                "limit_cents", DEFAULT_LIMITS.per_guest_cents
            )
        ),
        annual_cents=int(
            params.get(RuleKind.annual_account_limit, {}).get(
                "limit_cents", DEFAULT_LIMITS.annual_cents
            )
        ),
        min_lead_hours=int(
            params.get(RuleKind.min_lead_time_hours, {}).get(
                "hours", DEFAULT_LIMITS.min_lead_hours
            )
        ),
        government_manual=RuleKind.government_manual in params,
        same_day_manual=RuleKind.same_day_manual in params,
    )


@dataclass(frozen=True)
class RulesInput:
    """Everything ``decide()`` needs, as plain values — no DB, no clock, trivially testable."""

    account_resolved: bool
    event_resolved: bool
    quantity: int | None
    tier_named: bool
    per_seat_face_cents: int | None
    is_government: bool
    requester_limit_cents: int | None
    account_ytd_cents: int
    hours_until_event: float | None
    is_same_day: bool


def _usd(cents: float) -> str:
    return f"${cents / 100:,.0f}"


def decide(data: RulesInput, limits: RuleLimits) -> Decision:
    """The rules, as a pure function. Order encodes precedence: reject first (it dominates).

    A gift's value is ``quantity × per-seat face``. We can only compute it when both are known;
    rules that need the value simply don't fire when it's missing (which instead surfaces as a
    ``tier_unknown`` / ``missing_quantity`` triage reason below).
    """
    total = (
        data.quantity * data.per_seat_face_cents
        if data.quantity is not None and data.per_seat_face_cents is not None
        else None
    )

    # --- Hard stop: the annual cap. Only provable with a known account AND a computable total. ---
    if (
        data.account_resolved
        and total is not None
        and data.account_ytd_cents + total > limits.annual_cents
    ):
        return Decision(
            DecisionKind.reject,
            [
                Reason(
                    "annual_limit_exceeded",
                    f"a {_usd(total)} gift would put the account over its "
                    f"{_usd(limits.annual_cents)} annual limit "
                    f"({_usd(data.account_ytd_cents)} already gifted this year)",
                )
            ],
        )

    reasons: list[Reason] = []

    # --- Triage: a core field could not be resolved (a human must fill the gap). ---
    if not data.account_resolved:
        reasons.append(Reason("unresolved_account", "the client account could not be matched"))
    if not data.event_resolved:
        reasons.append(Reason("unresolved_event", "the event could not be matched"))
    if data.quantity is None:
        reasons.append(Reason("missing_quantity", "no quantity was given"))
    if not data.tier_named or data.per_seat_face_cents is None:
        reasons.append(
            Reason(
                "tier_unknown",
                "no seating tier was given, so the gift value can't be confirmed",
            )
        )
    if data.requester_limit_cents is None:
        reasons.append(Reason("unknown_requester", "the requester is not a recognized employee"))

    # --- Policy flags that a manager can approve past. ---
    if limits.government_manual and data.is_government:
        reasons.append(Reason("government_account", "government accounts require manual review"))
    if data.per_seat_face_cents is not None and data.per_seat_face_cents > limits.per_guest_cents:
        reasons.append(
            Reason(
                "over_per_guest_limit",
                f"{_usd(data.per_seat_face_cents)}/seat exceeds the "
                f"{_usd(limits.per_guest_cents)} per-guest gift limit",
            )
        )
    if (
        total is not None
        and data.requester_limit_cents is not None
        and total > data.requester_limit_cents
    ):
        reasons.append(
            Reason(
                "over_requester_limit",
                f"{_usd(total)} exceeds the requester's "
                f"{_usd(data.requester_limit_cents)} approval limit",
            )
        )
    if limits.same_day_manual and data.is_same_day:
        reasons.append(Reason("same_day", "same-day requests require manual review"))
    elif (
        data.hours_until_event is not None and data.hours_until_event < limits.min_lead_hours
    ):
        reasons.append(
            Reason(
                "insufficient_lead_time",
                f"event is in {data.hours_until_event:.0f}h, "
                f"under the {limits.min_lead_hours}h minimum",
            )
        )

    if reasons:
        return Decision(DecisionKind.needs_approval, reasons)
    return Decision(DecisionKind.auto_approve, [])


def _per_seat_face(session: Session, event_id: str, tier_value: str) -> int | None:
    """The face value (cents) of a seat of ``tier`` at ``event_id`` — all such seats share it."""
    return session.scalar(
        select(Inventory.face_value)
        .where(Inventory.event_id == event_id, Inventory.tier == tier_value)
        .limit(1)
    )


def evaluate_request(
    session: Session,
    ticket: TicketRequest,
    *,
    requester_email: str | None,
    now: datetime,
    limits: RuleLimits | None = None,
) -> Decision:
    """Assemble the facts for a resolved ``ticket`` from the DB and run the rules.

    ``now`` is the decision clock (the eval pins it; the orchestrator passes the real time). Timing
    rules use the venue's local calendar day, so "same-day" means same day *where the game is*.
    """
    limits = limits or load_rule_limits(session)

    account = (
        session.get(Account, ticket.resolved_account_id) if ticket.resolved_account_id else None
    )
    event = session.get(Event, ticket.resolved_event_id) if ticket.resolved_event_id else None
    requester = (
        session.scalar(select(Employee).where(Employee.email == requester_email))
        if requester_email
        else None
    )

    per_seat_face: int | None = None
    if event is not None and ticket.tier is not None:
        per_seat_face = _per_seat_face(session, event.id, ticket.tier.value)

    hours_until: float | None = None
    is_same_day = False
    if event is not None:
        hours_until = (event.starts_at - now).total_seconds() / 3600
        tz = ZoneInfo(event.venue.timezone)
        is_same_day = event.starts_at.astimezone(tz).date() == now.astimezone(tz).date()

    data = RulesInput(
        account_resolved=account is not None,
        event_resolved=event is not None,
        quantity=ticket.quantity,
        tier_named=ticket.tier is not None,
        per_seat_face_cents=per_seat_face,
        is_government=bool(account and account.is_government),
        requester_limit_cents=requester.approval_limit if requester else None,
        account_ytd_cents=account.annual_gift_total if account else 0,
        hours_until_event=hours_until,
        is_same_day=is_same_day,
    )
    return decide(data, limits)
