"""Spec for the intake schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ticketdesk.db.models import SeatTier
from ticketdesk.intake.schema import ExtractedRequest, TicketRequest


def test_extracted_defaults() -> None:
    extracted = ExtractedRequest(event_query="the Lakers game next Friday")
    assert extracted.quantity is None
    assert extracted.tier is None
    assert extracted.guest_names == []
    assert extracted.ambiguities == []


def test_tier_accepts_enum_value() -> None:
    extracted = ExtractedRequest(event_query="x", tier="lower_bowl")  # type: ignore[arg-type]
    assert extracted.tier is SeatTier.lower_bowl


def test_tier_rejects_unknown_value() -> None:
    with pytest.raises(ValidationError):
        ExtractedRequest(event_query="x", tier="floor_level")  # type: ignore[arg-type]


def test_quantity_must_be_positive() -> None:
    with pytest.raises(ValidationError):
        ExtractedRequest(event_query="x", quantity=0)


def test_from_extracted_carries_fields_and_leaves_ids_empty() -> None:
    extracted = ExtractedRequest(
        event_query="Lakers game",
        quantity=4,
        tier=SeatTier.courtside,
        account_name="Acme",
        date_hint="next Friday",
        business_reason="closing renewal",
        guest_names=["Dana"],
        ambiguities=["which Lakers game?"],
    )
    req = TicketRequest.from_extracted(extracted)
    assert req.event_query == "Lakers game"
    assert req.quantity == 4
    assert req.tier is SeatTier.courtside
    assert req.account_name == "Acme"
    assert req.guest_names == ["Dana"]
    assert req.ambiguities == ["which Lakers game?"]
    # Resolution hasn't run yet.
    assert req.resolved_event_id is None
    assert req.resolved_account_id is None
