"""Token pricing, for cost logging in the runs table and the metrics CLI.

Rates are USD per 1M tokens (input, output), from the Anthropic pricing table. Kept in one place so
cost math never drifts between the intake path and the metrics report.
"""

from __future__ import annotations

PRICING_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate the USD cost of a call. Unknown models cost 0.0 (logged but not priced)."""
    rate = PRICING_PER_MTOK.get(model)
    if rate is None:
        return 0.0
    input_rate, output_rate = rate
    return round(input_tokens / 1_000_000 * input_rate + output_tokens / 1_000_000 * output_rate, 6)
