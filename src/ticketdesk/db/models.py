"""SQLAlchemy 2 models for the Ticket Desk domain.

Conventions (agreed with Doruk):
- Readable, prefixed string primary keys (e.g. ``evt_0001``), assigned by the seed generator.
- Money stored as integer **cents** (never floats).
- Timestamps are timezone-aware and stored in **UTC**; venues carry an IANA ``timezone`` so local
  event times can be derived. Convert to local only at the edges (display / input).
- Orders are normalized: a seat's link lives on ``inventory.order_id`` and each guest is one
  ``order_guests`` row (no JSON lists of seats/guests on ``orders``).
- Enum columns are constrained to a fixed value set (a DB CHECK rejects anything else).
"""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Dialect, ForeignKey
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator[datetime]):
    """A datetime column that is always UTC.

    SQLite does not persist timezone info, so a plain ``DateTime(timezone=True)`` loses awareness
    on round-trip. This type requires tz-aware values on write (normalized to UTC) and re-attaches
    UTC on read, so every datetime coming out of the DB is an unambiguous UTC instant.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime passed to a UtcDateTime column; expected tz-aware")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC)


def _utc_dt() -> UtcDateTime:
    """A timezone-aware datetime column type (always stored and returned as UTC)."""
    return UtcDateTime()


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _enum(e: type[enum.Enum]) -> SAEnum:
    """Enum column that stores the member *value* (lowercase string) with a CHECK constraint."""
    return SAEnum(e, values_callable=lambda x: [m.value for m in x], validate_strings=True)


class Base(DeclarativeBase):
    pass


# --- Enums ---------------------------------------------------------------------------------------


class EventCategory(enum.StrEnum):
    basketball = "basketball"
    hockey = "hockey"
    baseball = "baseball"
    concert = "concert"
    other = "other"


class SeatTier(enum.StrEnum):
    courtside = "courtside"
    lower_bowl = "lower_bowl"
    club = "club"
    suite = "suite"
    upper_bowl = "upper_bowl"


class SeatStatus(enum.StrEnum):
    available = "available"
    held = "held"
    assigned = "assigned"


class RequestSource(enum.StrEnum):
    email = "email"
    form = "form"


class RequestStatus(enum.StrEnum):
    received = "received"
    parsed = "parsed"
    needs_approval = "needs_approval"
    approved = "approved"
    rejected = "rejected"
    allocated = "allocated"
    closed = "closed"
    failed = "failed"


class ApprovalKind(enum.StrEnum):
    auto = "auto"
    manager = "manager"


class OrderStatus(enum.StrEnum):
    reserved = "reserved"
    assigned = "assigned"
    cancelled = "cancelled"


class RuleKind(enum.StrEnum):
    per_guest_gift_limit = "per_guest_gift_limit"
    annual_account_limit = "annual_account_limit"
    government_manual = "government_manual"
    same_day_manual = "same_day_manual"
    min_lead_time_hours = "min_lead_time_hours"


class ApprovalAction(enum.StrEnum):
    reserve = "reserve"
    assign = "assign"


class RunStep(enum.StrEnum):
    intake_extract = "intake_extract"
    resolve = "resolve"
    rules = "rules"
    allocate = "allocate"
    notify = "notify"
    mcp_query = "mcp_query"


class RunOutcome(enum.StrEnum):
    ok = "ok"
    retry = "retry"
    error = "error"


# --- Core domain ---------------------------------------------------------------------------------


class Venue(Base):
    __tablename__ = "venues"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str]
    timezone: Mapped[str]  # IANA, e.g. "America/Los_Angeles"

    events: Mapped[list[Event]] = relationship(back_populates="venue")


class Event(Base):
    __tablename__ = "events"

    id: Mapped[str] = mapped_column(primary_key=True)
    venue_id: Mapped[str] = mapped_column(ForeignKey("venues.id"))
    name: Mapped[str]
    starts_at: Mapped[datetime] = mapped_column(_utc_dt())  # UTC
    category: Mapped[EventCategory] = mapped_column(_enum(EventCategory))

    venue: Mapped[Venue] = relationship(back_populates="events")
    inventory: Mapped[list[Inventory]] = relationship(back_populates="event")


class Inventory(Base):
    __tablename__ = "inventory"

    id: Mapped[str] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"))
    section: Mapped[str]
    row: Mapped[str]
    seat: Mapped[str]
    tier: Mapped[SeatTier] = mapped_column(_enum(SeatTier))
    face_value: Mapped[int]  # cents
    status: Mapped[SeatStatus] = mapped_column(_enum(SeatStatus), default=SeatStatus.available)
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.id"))

    event: Mapped[Event] = relationship(back_populates="inventory")
    order: Mapped[Order | None] = relationship(back_populates="seats")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    industry: Mapped[str]
    owner_employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"))
    is_government: Mapped[bool] = mapped_column(default=False)
    annual_gift_total: Mapped[int] = mapped_column(default=0)  # cents, this calendar year

    owner: Mapped[Employee] = relationship()


class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    email: Mapped[str] = mapped_column(unique=True)
    team: Mapped[str]
    manager_id: Mapped[str | None] = mapped_column(ForeignKey("employees.id"))
    approval_limit: Mapped[int]  # cents

    manager: Mapped[Employee | None] = relationship(
        remote_side="Employee.id", back_populates="reports"
    )
    reports: Mapped[list[Employee]] = relationship(back_populates="manager")


# --- Requests -> orders --------------------------------------------------------------------------


class Request(Base):
    __tablename__ = "requests"

    id: Mapped[str] = mapped_column(primary_key=True)
    raw_text: Mapped[str]
    source: Mapped[RequestSource] = mapped_column(_enum(RequestSource))
    requester_email: Mapped[str]
    requester_id: Mapped[str | None] = mapped_column(ForeignKey("employees.id"))
    parsed_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[RequestStatus] = mapped_column(
        _enum(RequestStatus), default=RequestStatus.received
    )
    created_at: Mapped[datetime] = mapped_column(_utc_dt(), default=_utcnow)

    requester: Mapped[Employee | None] = relationship()
    orders: Mapped[list[Order]] = relationship(back_populates="request")


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(primary_key=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"))
    approval_kind: Mapped[ApprovalKind] = mapped_column(_enum(ApprovalKind))
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("employees.id"))
    status: Mapped[OrderStatus] = mapped_column(_enum(OrderStatus), default=OrderStatus.reserved)
    created_at: Mapped[datetime] = mapped_column(_utc_dt(), default=_utcnow)

    request: Mapped[Request] = relationship(back_populates="orders")
    account: Mapped[Account] = relationship()
    event: Mapped[Event] = relationship()
    seats: Mapped[list[Inventory]] = relationship(back_populates="order")
    guests: Mapped[list[OrderGuest]] = relationship(back_populates="order")


class OrderGuest(Base):
    __tablename__ = "order_guests"

    id: Mapped[str] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"))
    seat_id: Mapped[str | None] = mapped_column(ForeignKey("inventory.id"))
    guest_name: Mapped[str]
    guest_email: Mapped[str | None]

    order: Mapped[Order] = relationship(back_populates="guests")
    seat: Mapped[Inventory | None] = relationship()


# --- Compliance, approvals, logging --------------------------------------------------------------


class ComplianceRule(Base):
    __tablename__ = "compliance_rules"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    kind: Mapped[RuleKind] = mapped_column(_enum(RuleKind))
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON)


class Approval(Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(unique=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("requests.id"))
    action: Mapped[ApprovalAction] = mapped_column(_enum(ApprovalAction))
    params_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(_utc_dt())
    used: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(_utc_dt(), default=_utcnow)
    created_by: Mapped[str]


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(primary_key=True)
    request_id: Mapped[str | None] = mapped_column(ForeignKey("requests.id"))
    step: Mapped[RunStep] = mapped_column(_enum(RunStep))
    model: Mapped[str | None]
    prompt_version: Mapped[str | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost_usd: Mapped[float | None]
    latency_ms: Mapped[int | None]
    outcome: Mapped[RunOutcome] = mapped_column(_enum(RunOutcome))
    human_fixed: Mapped[bool] = mapped_column(default=False)
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(_utc_dt(), default=_utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(_utc_dt(), default=_utcnow)
    actor: Mapped[str]
    action: Mapped[str]
    entity: Mapped[str]
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str | None]
