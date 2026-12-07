"""Spec for the Mailpit notifier: renders the right email per event, and is best-effort on failure.

SMTP is mocked — no socket is ever opened — so these tests capture the sent message and the
recipient/subject/link without a running Mailpit.
"""

from __future__ import annotations

from email.message import EmailMessage
from typing import Any

import pytest

from ticketdesk.domain.orchestrator import NotifyEvent
from ticketdesk.notify import mailpit_notifier


class _FakeSMTP:
    """Captures send_message instead of talking to a server."""

    sent: list[EmailMessage] = []

    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.host, self.port = host, port

    def __enter__(self) -> _FakeSMTP:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def send_message(self, msg: EmailMessage) -> None:
        _FakeSMTP.sent.append(msg)


@pytest.fixture(autouse=True)
def _reset() -> None:
    _FakeSMTP.sent = []


def _notifier(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr("ticketdesk.notify.smtplib.SMTP", _FakeSMTP)
    return mailpit_notifier(
        host="localhost", port=1025, sender="desk@x.example",
        approvals_inbox="approvals@x.example", approval_base_url="http://localhost:8000",
    )


def test_pending_approval_emails_inbox_with_link(monkeypatch: pytest.MonkeyPatch) -> None:
    notify = _notifier(monkeypatch)
    notify(NotifyEvent("pending_approval", "req_7", "ava@x.example", "government_account"))

    [msg] = _FakeSMTP.sent
    assert msg["To"] == "approvals@x.example"
    assert "Approval needed" in msg["Subject"]
    assert "http://localhost:8000/approvals/req_7" in msg.get_content()


def test_fulfilled_emails_requester(monkeypatch: pytest.MonkeyPatch) -> None:
    notify = _notifier(monkeypatch)
    notify(NotifyEvent("fulfilled", "req_8", "ava@x.example", "order ord_1"))

    [msg] = _FakeSMTP.sent
    assert msg["To"] == "ava@x.example"
    assert "confirmed" in msg["Subject"]


def test_rejected_emails_requester_with_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    notify = _notifier(monkeypatch)
    notify(NotifyEvent("rejected", "req_9", "ava@x.example", "annual_limit_exceeded"))

    [msg] = _FakeSMTP.sent
    assert msg["To"] == "ava@x.example"
    assert "annual_limit_exceeded" in msg.get_content()


def test_send_failure_is_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: object, **kwargs: object) -> None:
        raise OSError("connection refused")

    monkeypatch.setattr("ticketdesk.notify.smtplib.SMTP", _boom)
    notify = mailpit_notifier(host="localhost", port=1025)
    # Must not raise — a down mailbox cannot break the pipeline.
    notify(NotifyEvent("fulfilled", "req_10", "ava@x.example", "order ord_2"))
