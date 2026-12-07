"""Runtime configuration, read from the environment (and `.env` when present).

Model names are read here and never hard-coded in logic: the cheap model is the default, the strong
model is the fallback after repeated validation failures.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    anthropic_api_key: str | None
    cheap_model: str
    strong_model: str
    prompt_version: str
    db_path: str
    seed_base_date: date  # events are seeded relative to this; pin it for reproducible evals
    # Notification (Mailpit in the demo; no real mail is ever sent).
    smtp_host: str
    smtp_port: int
    notify_from: str
    approvals_inbox: str  # where a pending-approval email (with the link) is sent
    approval_base_url: str  # base for the approval-page link in that email


def load_config() -> Config:
    raw_base = os.environ.get("SEED_BASE_DATE")
    return Config(
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
        cheap_model=os.environ.get("CHEAP_MODEL", "claude-haiku-5-5"),
        strong_model=os.environ.get("STRONG_MODEL", "claude-sonnet-5-5"),
        prompt_version=os.environ.get("PROMPT_VERSION", "v0"),
        db_path=os.environ.get("DB_PATH", "ticketdesk.db"),
        seed_base_date=date.fromisoformat(raw_base) if raw_base else date.today(),
        smtp_host=os.environ.get("SMTP_HOST", "localhost"),
        smtp_port=int(os.environ.get("SMTP_PORT", "1025")),
        notify_from=os.environ.get("NOTIFY_FROM", "ticketdesk@suiteside.example"),
        approvals_inbox=os.environ.get("APPROVALS_INBOX", "approvals@suiteside.example"),
        approval_base_url=os.environ.get("APPROVAL_BASE_URL", "http://localhost:8000"),
    )
