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


def load_config() -> Config:
    raw_base = os.environ.get("SEED_BASE_DATE")
    return Config(
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
        cheap_model=os.environ.get("CHEAP_MODEL", "claude-haiku-5-5"),
        strong_model=os.environ.get("STRONG_MODEL", "claude-sonnet-5-5"),
        prompt_version=os.environ.get("PROMPT_VERSION", "v0"),
        db_path=os.environ.get("DB_PATH", "ticketdesk.db"),
        seed_base_date=date.fromisoformat(raw_base) if raw_base else date.today(),
    )
