"""Approval tokens — the single-use capability that gates every write.

No seat ever moves without one of these. A token is an opaque, DB-backed, single-use string bound
to a specific ``request_id`` *and* a specific ``action`` (reserve vs assign), with a short TTL.
Both paths mint the *same* kind of token: a manager approving in the UI, and the ``auto_approve``
branch minting one programmatically. The write tools call :func:`consume_approval_token`, so a valid
token is spent exactly once — a replay, a wrong-request token, or an expired one is refused.

Why a token and not a boolean "approved" flag? Because the thing that performs the write (an MCP
tool Claude can call) is outside the trust boundary. A capability the caller must present — minted
only by the approval path, verifiable in plain Python here — means the model literally cannot write
without having been handed authorization for *this* request and *this* action.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ticketdesk.db.models import Approval, ApprovalAction
from ticketdesk.ids import new_id

DEFAULT_TTL = timedelta(hours=1)


class ApprovalError(Exception):
    """A token check failed. The message is safe to show the caller as the refusal reason."""


def mint_approval_token(
    session: Session,
    *,
    request_id: str,
    action: ApprovalAction,
    params: dict[str, Any],
    created_by: str,
    now: datetime,
    ttl: timedelta = DEFAULT_TTL,
) -> Approval:
    """Create and persist a fresh token. Returns the ``Approval`` row (``.token`` is the secret).

    ``created_by`` records who authorized it — a manager's employee id, or ``"system:auto"`` for the
    auto-approve path. ``params`` is stored for the audit trail (what was authorized). The caller
    owns the transaction (we ``flush`` so the row is queryable, but do not ``commit``).
    """
    approval = Approval(
        id=new_id("appr"),
        token=secrets.token_urlsafe(32),
        request_id=request_id,
        action=action,
        params_json=params,
        expires_at=now + ttl,
        used=False,
        created_by=created_by,
        created_at=now,
    )
    session.add(approval)
    session.flush()
    return approval


def verify_approval_token(
    session: Session,
    *,
    token: str,
    request_id: str,
    action: ApprovalAction,
    now: datetime,
) -> Approval:
    """Return the ``Approval`` iff the token is valid for this request+action right now.

    Raises :class:`ApprovalError` (never mutates) when the token is unknown, bound to a different
    request, authorizes a different action, has already been used, or has expired. Checks run
    cheapest/most-specific first so the refusal reason is the most useful one.
    """
    approval = session.scalar(select(Approval).where(Approval.token == token))
    if approval is None:
        raise ApprovalError("unknown approval token")
    if approval.request_id != request_id:
        raise ApprovalError("approval token is for a different request")
    if approval.action != action:
        raise ApprovalError(
            f"approval token authorizes '{approval.action.value}', not '{action.value}'"
        )
    if approval.used:
        raise ApprovalError("approval token has already been used")
    if now >= approval.expires_at:
        raise ApprovalError("approval token has expired")
    return approval


def consume_approval_token(
    session: Session,
    *,
    token: str,
    request_id: str,
    action: ApprovalAction,
    now: datetime,
) -> Approval:
    """Verify a token and mark it used in the same step — single-use enforced. Caller commits."""
    approval = verify_approval_token(
        session, token=token, request_id=request_id, action=action, now=now
    )
    approval.used = True
    session.flush()
    return approval
