"""Extraction: raw request text -> ExtractedRequest via Claude structured output.

Uses the Anthropic SDK's ``messages.parse`` with a Pydantic ``output_format`` so the response is
validated against the schema. The model and prompt version come from config; the model only extracts
what the text says — it cannot emit DB IDs (that's the resolution step). Returns the extraction plus
the telemetry (model, tokens, cost, latency) the caller logs to the runs table.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import anthropic

from ticketdesk.config import load_config
from ticketdesk.intake.schema import ExtractedRequest
from ticketdesk.metrics.pricing import estimate_cost_usd

SYSTEM_PROMPT = (
    "You extract structured ticket requests for Suiteside Hospitality's corporate-ticket "
    "desk (a fictional demo). From the message, fill the fields: the event as described, "
    "quantity, the seating tier (only if the requester named one — map it to one of the "
    "allowed tier values, else null), the client account, any date phrase (verbatim), the "
    "business reason, and named guests. Put anything unclear or missing (e.g. no quantity, or "
    "an event that could match several games) in 'ambiguities'. Do not guess database IDs or "
    "invent details the message does not contain; leave unknown fields null or empty."
)


@dataclass(frozen=True)
class ExtractionResult:
    request: ExtractedRequest
    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int


def extract_request(
    text: str,
    *,
    client: Any | None = None,
    model: str | None = None,
    feedback: str | None = None,
) -> ExtractionResult:
    """Extract an ``ExtractedRequest`` from free text, with telemetry for logging.

    Pass ``client`` (anything exposing ``messages.parse``) in tests to avoid a real API call — the
    seam is typed ``Any`` on purpose. ``model`` overrides the configured default (cheap model); the
    retry path uses it to escalate to the strong model. ``feedback`` is appended to the system
    prompt on a re-ask so the model can correct a previous invalid response.
    """
    cfg = load_config()
    model = model or cfg.cheap_model
    active: Any = (
        client if client is not None else anthropic.Anthropic(api_key=cfg.anthropic_api_key)
    )

    system = SYSTEM_PROMPT
    if feedback:
        system = f"{SYSTEM_PROMPT}\n\nYour previous response was invalid: {feedback}\nCorrect it."

    start = time.perf_counter()
    response = active.messages.parse(
        model=model,
        max_tokens=1024,
        system=system,
        messages=[{"role": "user", "content": text}],
        output_format=ExtractedRequest,
    )
    latency_ms = int((time.perf_counter() - start) * 1000)

    usage = response.usage
    return ExtractionResult(
        request=response.parsed_output,
        model=model,
        prompt_version=cfg.prompt_version,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cost_usd=estimate_cost_usd(model, usage.input_tokens, usage.output_tokens),
        latency_ms=latency_ms,
    )
