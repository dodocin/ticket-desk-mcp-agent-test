"""Append-only audit log — one row for every state mutation, with the acting identity.

Separate from ``runs`` (which is telemetry: cost/latency/outcome per step). ``audit_log`` answers
"who changed what, and from what to what" — the record you'd hand an auditor. It has no foreign
keys on purpose: ``entity`` is a free-text reference (an order id, a request id) so the log can
record anything without a schema change.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ticketdesk.db.models import AuditLog
from ticketdesk.ids import new_id


def record_audit(
    session: Session,
    *,
    actor: str,
    action: str,
    entity: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
) -> None:
    """Append one audit row on the caller's session (caller commits).

    ``actor`` is who did it (an employee id, or ``"system:auto"``); ``action`` is a verb
    (``"reserve_tickets"``); ``entity`` is what it touched (``"ord_abc123"``); ``before``/``after``
    capture the state change for anything reversible.
    """
    session.add(
        AuditLog(
            id=new_id("aud"),
            actor=actor,
            action=action,
            entity=entity,
            before_json=before,
            after_json=after,
            reason=reason,
        )
    )
