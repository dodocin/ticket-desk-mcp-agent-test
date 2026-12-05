"""Spec for intake extraction (model mocked) and cost pricing."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ticketdesk.config import load_config
from ticketdesk.intake.extract import extract_request
from ticketdesk.intake.schema import ExtractedRequest
from ticketdesk.metrics.pricing import estimate_cost_usd


class FakeMessages:
    def __init__(self, parsed: ExtractedRequest, usage: Any) -> None:
        self._parsed = parsed
        self._usage = usage
        self.calls: list[dict[str, Any]] = []

    def parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return SimpleNamespace(parsed_output=self._parsed, usage=self._usage)


class FakeClient:
    def __init__(self, parsed: ExtractedRequest, usage: Any) -> None:
        self.messages = FakeMessages(parsed, usage)


def _usage(inp: int, out: int) -> Any:
    return SimpleNamespace(input_tokens=inp, output_tokens=out)


def test_pricing_known_and_unknown_models() -> None:
    assert estimate_cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)
    assert estimate_cost_usd("claude-sonnet-5-5", 1_000_000, 0) == pytest.approx(2.0)
    assert estimate_cost_usd("unknown-model", 1_000_000, 1_000_000) == 0.0


def test_extract_returns_parsed_request_and_telemetry() -> None:
    parsed = ExtractedRequest(
        event_query="Lakers game next Friday", quantity=4, account_name="Acme"
    )
    client = FakeClient(parsed, _usage(100, 20))

    result = extract_request("Need 4 Lakers tickets for Acme next Friday", client=client)

    assert result.request is parsed
    assert result.model == load_config().cheap_model
    assert result.input_tokens == 100
    assert result.output_tokens == 20
    assert result.cost_usd == estimate_cost_usd(result.model, 100, 20)
    assert result.latency_ms >= 0


def test_extract_passes_schema_and_system_prompt() -> None:
    parsed = ExtractedRequest(event_query="x")
    client = FakeClient(parsed, _usage(10, 2))

    extract_request("hi", client=client)

    call = client.messages.calls[0]
    assert call["output_format"] is ExtractedRequest
    assert call["system"]  # a system prompt was sent
    assert call["messages"][0]["content"] == "hi"


def test_extract_model_override_is_used_and_priced() -> None:
    parsed = ExtractedRequest(event_query="x")
    client = FakeClient(parsed, _usage(1_000_000, 0))

    result = extract_request("hi", client=client, model="claude-sonnet-5-5")

    assert result.model == "claude-sonnet-5-5"
    assert result.cost_usd == pytest.approx(2.0)  # sonnet input rate
