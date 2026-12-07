"""Cost estimates from the (owner-editable) price table. Every amount here is an ESTIMATE: prices are copied from
provider pricing pages on a read date and may be outdated; no provider in v0.6 reports money per request.

Cost kinds stored on usage records:

* ``calculated`` — provider-reported **token** usage x configured price (the normal case; labelled "Estimated").
* ``estimated``  — the provider reported no usage (or the worker stopped mid-call): the reservation is used.
* ``simulated``  — simulated provider, always 0.
* ``unknown``    — not used for paid calls (a paid model without a price is refused before the call).
"""

from __future__ import annotations

from decimal import ROUND_UP, Decimal
from typing import Any

from ai_engine.types import Usage

MTOK = Decimal(1_000_000)
_Q = Decimal("0.000001")
COST_KIND_LABELS = {
    "calculated": "Estimated (provider-reported tokens x configured price)",
    "estimated": "Estimated (reservation; no usage reported)",
    "simulated": "Simulated (no cost)",
    "unknown": "Unknown",
}


def _d(value: Any) -> Decimal:
    if value is None:
        return Decimal(0)
    return Decimal(str(value))


def cost(
    price: dict[str, Any] | None, input_tokens: int, output_tokens: int, cache_read: int = 0, cache_write: int = 0
):
    """Decimal USD cost (rounded up to 1e-6). ``price=None`` -> 0 (simulated)."""
    if not price:
        return Decimal(0)
    threshold = price.get("long_context_threshold")
    long_ctx = threshold is not None and (input_tokens + cache_read + cache_write) > int(threshold)
    in_rate = _d(
        price.get("long_input_per_mtok")
        if long_ctx and price.get("long_input_per_mtok") is not None
        else price.get("input_per_mtok")
    )
    out_rate = _d(
        price.get("long_output_per_mtok")
        if long_ctx and price.get("long_output_per_mtok") is not None
        else price.get("output_per_mtok")
    )
    read_rate = _d(
        price.get("cache_read_per_mtok")
        if price.get("cache_read_per_mtok") is not None
        else price.get("input_per_mtok")
    )
    write_rate = _d(
        price.get("cache_write_per_mtok")
        if price.get("cache_write_per_mtok") is not None
        else price.get("input_per_mtok")
    )
    total = (
        Decimal(input_tokens) * in_rate
        + Decimal(output_tokens) * out_rate
        + Decimal(cache_read) * read_rate
        + Decimal(cache_write) * write_rate
    ) / MTOK
    return total.quantize(_Q, rounding=ROUND_UP)


def usage_cost(price: dict[str, Any] | None, usage: Usage) -> Decimal:
    return cost(price, usage.input_tokens, usage.output_tokens, usage.cache_read_tokens, usage.cache_write_tokens)


def reservation_amount(price: dict[str, Any] | None, estimated_input_tokens: int, max_output_tokens: int) -> Decimal:
    """Conservative upper bound: the whole input at the (long-context if applicable) input rate plus the full output
    allowance. The provider enforces ``max_output_tokens``, so actual cost exceeds this only if the input estimate
    (characters / 3) undercounts or the configured price is out of date."""
    return cost(price, estimated_input_tokens, max_output_tokens)


def price_source(price: dict[str, Any] | None) -> dict[str, Any]:
    if not price:
        return {"price_source": None, "price_date": None}
    return {"price_source": price.get("source_url"), "price_date": price.get("read_date")}
