"""Estimated cost of a call, for spend limits and the usage page.

Anthropic first-party list prices in USD per million tokens, as published
2026-11-03. These are *estimates*: the invoice is the source of truth (the
workout-tracker's scripts/ai-spend.sh pattern reads real spend).

An Anthropic model missing from this table is priced as the most expensive
one listed, so a typo or a new model can only make limits stricter, never
looser. Local (OpenAI-compatible, model-hub) models cost nothing per token.
"""

from __future__ import annotations

from dataclasses import dataclass

PRICES_AS_OF = "2026-11-03"


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    # Above this prompt size the per-token price changes (Haiku 5.5 only).
    long_context_threshold: int | None = None
    long_input: float | None = None
    long_output: float | None = None


ANTHROPIC: dict[str, Price] = {
    "claude-fable-5-2": Price(8.00, 40.00),
    "claude-fable-5-1": Price(10.00, 50.00),
    "claude-fable-5": Price(10.00, 50.00),
    "claude-opus-5-5": Price(4.00, 20.00),
    "claude-opus-5": Price(5.00, 25.00),
    "claude-opus-4-8": Price(5.00, 25.00),
    "claude-opus-4-7": Price(5.00, 25.00),
    "claude-opus-4-6": Price(5.00, 25.00),
    "claude-sonnet-5-5": Price(2.00, 10.00),
    "claude-sonnet-5": Price(2.00, 10.00),
    "claude-sonnet-4-6": Price(3.00, 15.00),
    "claude-haiku-5-5": Price(0.10, 0.50, 100_000, 0.50, 2.50),
    "claude-haiku-4-5": Price(1.00, 5.00),
}

_MOST_EXPENSIVE = max(ANTHROPIC.values(), key=lambda p: p.input + p.output)


def anthropic_price(model: str) -> tuple[Price, bool]:
    """(price, known). Unknown models get the most expensive price."""
    price = ANTHROPIC.get(model)
    return (price, True) if price else (_MOST_EXPENSIVE, False)


def estimate(kind: str, model: str, input_tokens: int, output_tokens: int) -> float:
    if kind != "anthropic":
        return 0.0
    price, _ = anthropic_price(model)
    inp, out = price.input, price.output
    if price.long_context_threshold and input_tokens > price.long_context_threshold:
        inp, out = price.long_input, price.long_output
    return round((input_tokens * inp + output_tokens * out) / 1_000_000, 6)
