# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""0.1.8 (core): the read-only price lookup other plugins use (`lens.ext["cost"].read_api`).
Reads the price table only; never creates the cost folder, never writes the ledger."""
from __future__ import annotations

from . import prices
from .core import paths

READ_API = 1


def cost_of(provider: str, model: str | None, host_class: str | None, usage: dict | None) -> tuple[float | None, str]:
    """(USD, why) for one request's reported usage (keys input_tokens, output_tokens, cache_read_tokens,
    cache_write_tokens), priced with the user's table exactly as `mll cost` prices a ledger row; (None, why) when there
    is no usable table, no price for it, or no usage."""
    u = usage if isinstance(usage, dict) else {}
    vals = {k: u.get(k) if isinstance(u.get(k), int) and not isinstance(u.get(k), bool) and u.get(k) >= 0 else None
            for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}
    if vals["input_tokens"] is None and vals["output_tokens"] is None:
        return None, "no usage reported"
    try:
        p = paths(create=False)
        if not p["dir"].is_dir():
            return None, "no usable price table (run `mll cost init`)"
        table = prices.load(p["prices"])
    except (prices.TableError, OSError):
        return None, "no usable price table"
    pr, why = prices.lookup(table, provider or "", model, host_class)
    if pr is None:
        return None, why
    return prices.cost(pr, provider or "", vals["input_tokens"] or 0, vals["output_tokens"] or 0,
                       vals["cache_read_tokens"] or 0, vals["cache_write_tokens"] or 0), why
