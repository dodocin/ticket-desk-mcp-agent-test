"""Spec for the single-use approval token — the write guardrail.

The five ways a token must fail (unknown, wrong request, wrong action, used, expired) plus the
single-use property, all on the seeded DB (tokens reference a real request via FK).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from ticketdesk.db.database import create_schema, session_factory
from ticketdesk.db.models import ApprovalAction
from ticketdesk.db.seed import generate
from ticketdesk.domain.approval_tokens import (
    ApprovalError,
    consume_approval_token,
    mint_approval_token,
    verify_approval_token,
)

T0 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
REQ = "req_0003"  # a seeded request


@pytest.fixture
def session(tmp_path: Path) -> Iterator[Session]:
    path = tmp_path / "tokens.db"
    create_schema(path)
    factory = session_factory(path)
    with factory() as s:
        generate(s)
    with factory() as s:
        yield s


def _mint(session: Session, **overrides: object) -> str:
    kwargs: dict[str, object] = dict(
        request_id=REQ,
        action=ApprovalAction.reserve,
        params={"quantity": 4},
        created_by="emp_004",
        now=T0,
    )
    kwargs.update(overrides)
    return mint_approval_token(session, **kwargs).token  # type: ignore[arg-type]


def test_valid_token_verifies(session: Session) -> None:
    token = _mint(session)
    approval = verify_approval_token(
        session, token=token, request_id=REQ, action=ApprovalAction.reserve, now=T0
    )
    assert approval.token == token
    assert approval.used is False  # verify does not mutate


def test_unknown_token_fails(session: Session) -> None:
    with pytest.raises(ApprovalError, match="unknown"):
        verify_approval_token(
            session, token="nope", request_id=REQ, action=ApprovalAction.reserve, now=T0
        )


def test_wrong_request_fails(session: Session) -> None:
    token = _mint(session)
    with pytest.raises(ApprovalError, match="different request"):
        verify_approval_token(
            session, token=token, request_id="req_0001", action=ApprovalAction.reserve, now=T0
        )


def test_action_mismatch_fails(session: Session) -> None:
    token = _mint(session, action=ApprovalAction.reserve)
    with pytest.raises(ApprovalError, match="authorizes 'reserve'"):
        verify_approval_token(
            session, token=token, request_id=REQ, action=ApprovalAction.assign, now=T0
        )


def test_expired_fails(session: Session) -> None:
    token = _mint(session, ttl=timedelta(hours=1))
    with pytest.raises(ApprovalError, match="expired"):
        verify_approval_token(
            session,
            token=token,
            request_id=REQ,
            action=ApprovalAction.reserve,
            now=T0 + timedelta(hours=2),
        )


def test_consume_is_single_use(session: Session) -> None:
    token = _mint(session)
    consume_approval_token(
        session, token=token, request_id=REQ, action=ApprovalAction.reserve, now=T0
    )
    # A second use of the same token must fail.
    with pytest.raises(ApprovalError, match="already been used"):
        consume_approval_token(
            session, token=token, request_id=REQ, action=ApprovalAction.reserve, now=T0
        )


def test_used_token_fails_verify(session: Session) -> None:
    token = _mint(session)
    consume_approval_token(
        session, token=token, request_id=REQ, action=ApprovalAction.reserve, now=T0
    )
    with pytest.raises(ApprovalError, match="already been used"):
        verify_approval_token(
            session, token=token, request_id=REQ, action=ApprovalAction.reserve, now=T0
        )
