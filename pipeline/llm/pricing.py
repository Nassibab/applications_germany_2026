"""USD-per-million-token price table for local cost estimates.

None of the provider APIs return a dollar amount on the call response —
only token counts. Update this table when vendor list prices change.
"""

from __future__ import annotations

from typing import Any

# Snapshot date for records / reports (ISO date).
PRICING_AS_OF = "2026-08-14"

# USD per 1_000_000 tokens (or per query for search).
# Keys are model-id prefixes; longest matching prefix wins.
MODEL_PRICES: dict[str, dict[str, float]] = {
    # Anthropic — Claude Sonnet 5
    "claude-sonnet-5": {
        "input": 2.0,
        "output": 10.0,
        "cache_write_5m": 2.50,  # 1.25x input
        "cache_write_1h": 4.0,  # 2x input
        "cache_read": 0.20,  # 0.1x input
    },
    # OpenAI — GPT-5.6 Terra (short context / standard)
    "gpt-5.6-terra": {
        "input": 2.0,
        "output": 12.0,
        "cache_read": 0.20,
        "cache_write": 2.50,
    },
    # Gemini
    "gemini-3.5-flash-lite": {
        "input": 0.30,
        "output": 2.50,
        "cache_read": 0.03,
    },
    "gemini-3.5-flash": {
        "input": 1.50,
        "output": 9.00,
        "cache_read": 0.15,
    },
}

# Google Search grounding (paid rate; free quota not tracked locally).
# Labeled as estimate in usage records.
GEMINI_SEARCH_USD_PER_1000_QUERIES = 14.0


def resolve_prices(model: str) -> dict[str, float] | None:
    """Return price dict for model, matching longest known prefix."""
    model = (model or "").strip().lower()
    if not model:
        return None
    best: str | None = None
    for prefix in MODEL_PRICES:
        if model == prefix or model.startswith(prefix):
            if best is None or len(prefix) > len(best):
                best = prefix
    if best is None:
        return None
    return MODEL_PRICES[best]


def estimate_usd(
    *,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    cache_write_5m_tokens: int = 0,
    cache_write_1h_tokens: int = 0,
    search_queries: int = 0,
) -> tuple[float, str | None]:
    """Estimate USD for one call. Returns (usd, note_or_None).

    ``note`` is set when prices are missing or Search is billed at paid rate
    (free monthly quota is unknown locally).
    """
    prices = resolve_prices(model)
    notes: list[str] = []
    usd = 0.0
    million = 1_000_000.0

    if prices is None:
        notes.append(f"unknown model pricing: {model!r}")
    else:
        # Non-cached input = input minus cache-read (providers usually report
        # total input including cached; bill cache at cache rate).
        billed_input = max(0, int(input_tokens) - int(cache_read_tokens))
        usd += billed_input * prices.get("input", 0.0) / million
        usd += int(output_tokens) * prices.get("output", 0.0) / million
        usd += int(cache_read_tokens) * prices.get("cache_read", prices.get("input", 0.0) * 0.1) / million

        # Anthropic-style 5m / 1h cache writes
        if cache_write_5m_tokens:
            rate = prices.get("cache_write_5m", prices.get("input", 0.0) * 1.25)
            usd += int(cache_write_5m_tokens) * rate / million
        if cache_write_1h_tokens:
            rate = prices.get("cache_write_1h", prices.get("input", 0.0) * 2.0)
            usd += int(cache_write_1h_tokens) * rate / million
        # Generic cache write (OpenAI)
        if cache_write_tokens:
            rate = prices.get("cache_write", prices.get("input", 0.0) * 1.25)
            usd += int(cache_write_tokens) * rate / million

    if search_queries > 0:
        usd += int(search_queries) * GEMINI_SEARCH_USD_PER_1000_QUERIES / 1000.0
        notes.append(
            "search at paid rate ($14/1k); free monthly quota not tracked"
        )

    note = "; ".join(notes) if notes else None
    return round(usd, 6), note


def price_row_for_display(model: str) -> dict[str, Any]:
    """Small dict for reports."""
    p = resolve_prices(model)
    return {
        "model": model,
        "matched": bool(p),
        "prices": dict(p) if p else None,
        "pricing_as_of": PRICING_AS_OF,
    }
