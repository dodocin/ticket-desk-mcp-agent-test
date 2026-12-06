"""Intake schemas.

Two models, on purpose:
- ``ExtractedRequest`` is what the LLM returns — only the fields it can know from the text. It
  cannot emit database IDs, so it can't hallucinate a ``resolved_event_id``.
- ``TicketRequest`` is the full record after the (deterministic, code-based) resolution step fills
  the ``resolved_*`` IDs and appends any ambiguities it finds.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from ticketdesk.db.models import SeatTier


class ExtractedRequest(BaseModel):
    """The structured output the model produces from the raw request text."""

    event_query: str = Field(description="The event as the requester described it.")
    quantity: int | None = Field(
        default=None, ge=1, description="Number of tickets requested, or null if not stated."
    )
    tier: SeatTier | None = Field(
        default=None,
        description=(
            "The seating tier the requester named, mapped to one of courtside, suite, club, "
            'lower_bowl, upper_bowl (e.g. "courtside"->courtside, "lower bowl"/"lowers"->'
            'lower_bowl, "box"/"suite"->suite, "nosebleeds"/"uppers"->upper_bowl). Null if no '
            "tier is mentioned."
        ),
    )
    account_name: str | None = Field(
        default=None, description="The client account the tickets are for, as described."
    )
    date_hint: str | None = Field(
        default=None, description='Any date phrase, verbatim, e.g. "next Friday".'
    )
    business_reason: str | None = Field(
        default=None, description='Why they need them, e.g. "closing their renewal".'
    )
    guest_names: list[str] = Field(
        default_factory=list, description="Named guests mentioned, if any."
    )
    ambiguities: list[str] = Field(
        default_factory=list,
        description="Anything unclear or missing the requester should clarify.",
    )


class TicketRequest(BaseModel):
    """A fully resolved request: extraction + the IDs matched by the resolution step."""

    event_query: str
    resolved_event_id: str | None = None
    quantity: int | None = Field(default=None, ge=1)
    tier: SeatTier | None = None
    account_name: str | None = None
    resolved_account_id: str | None = None
    date_hint: str | None = None
    business_reason: str | None = None
    guest_names: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)

    @classmethod
    def from_extracted(cls, extracted: ExtractedRequest) -> TicketRequest:
        """Build an unresolved TicketRequest from an extraction (IDs still empty)."""
        return cls(
            event_query=extracted.event_query,
            quantity=extracted.quantity,
            tier=extracted.tier,
            account_name=extracted.account_name,
            date_hint=extracted.date_hint,
            business_reason=extracted.business_reason,
            guest_names=list(extracted.guest_names),
            ambiguities=list(extracted.ambiguities),
        )
