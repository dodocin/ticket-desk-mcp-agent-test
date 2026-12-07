"""Email notifications — in the demo, straight to Mailpit over SMTP. No real mail is ever sent.

The orchestrator takes an injected ``Notifier`` (``Callable[[NotifyEvent], None]``); this builds one
backed by SMTP. It is deliberately **best-effort**: a mailbox that is down or slow must never break
the request pipeline, so every send is wrapped and a failure is logged, not raised.

Recipients:
    fulfilled / rejected  -> the requester (their request went through, or didn't).
    pending_approval      -> an approvals inbox, with a link to the fallback approval page; this is
                             the fallback for when n8n/Slack isn't routing approvals to a manager.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from ticketdesk.config import load_config
from ticketdesk.domain.orchestrator import Notifier, NotifyEvent

logger = logging.getLogger(__name__)

_SMTP_TIMEOUT = 2.0  # seconds; short so a missing Mailpit doesn't stall a request


def _render(event: NotifyEvent, approval_base_url: str) -> tuple[str, str]:
    """Subject + plain-text body for one event."""
    if event.kind == "fulfilled":
        return (
            f"Your ticket request {event.request_id} is confirmed",
            f"Good news — your request has been allocated ({event.detail}).",
        )
    if event.kind == "rejected":
        return (
            f"Your ticket request {event.request_id} was declined",
            f"Your request could not be approved. Reason: {event.detail}.",
        )
    # pending_approval
    link = f"{approval_base_url.rstrip('/')}/approvals/{event.request_id}"
    return (
        f"Approval needed: request {event.request_id}",
        f"A ticket request from {event.requester_email or 'a requester'} needs review "
        f"({event.detail}).\n\nReview and decide here: {link}",
    )


def _recipient(event: NotifyEvent, approvals_inbox: str) -> str:
    if event.kind == "pending_approval":
        return approvals_inbox
    return event.requester_email or approvals_inbox


def mailpit_notifier(
    *,
    host: str | None = None,
    port: int | None = None,
    sender: str | None = None,
    approvals_inbox: str | None = None,
    approval_base_url: str | None = None,
) -> Notifier:
    """Build a best-effort SMTP notifier. Defaults come from config (Mailpit on localhost:1025)."""
    cfg = load_config()
    host = host or cfg.smtp_host
    port = port or cfg.smtp_port
    sender = sender or cfg.notify_from
    approvals_inbox = approvals_inbox or cfg.approvals_inbox
    approval_base_url = approval_base_url or cfg.approval_base_url

    def notify(event: NotifyEvent) -> None:
        subject, body = _render(event, approval_base_url)
        msg = EmailMessage()
        msg["From"] = sender
        msg["To"] = _recipient(event, approvals_inbox)
        msg["Subject"] = subject
        msg.set_content(body)
        try:
            with smtplib.SMTP(host, port, timeout=_SMTP_TIMEOUT) as smtp:
                smtp.send_message(msg)
        except OSError as exc:  # connection refused, timeout, DNS — never fatal
            logger.warning("notify %s for %s failed: %s", event.kind, event.request_id, exc)

    return notify
