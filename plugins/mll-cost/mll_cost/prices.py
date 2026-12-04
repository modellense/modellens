# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The local, user-editable price table (`mll_home/cost/prices.yaml`). Never fetched; the template holds no price.

Entries: `{provider, model, input_per_mtok, output_per_mtok[, cache_read_per_mtok, cache_write_per_mtok]}` with `model`
an exact id or a glob (`fnmatchcase`), or `{host_class, …}` for a whole host class (e.g. `loopback`). Lookup: a
host-class entry for the request's host class first, then the exact model id, then the longest matching glob; two
equally long matching globs are ambiguous (no price, with the reason).: an entry about a
host says what that server costs whatever model name it serves (a local server serving `gpt-4o` is not OpenAI's
price). Cache writes without their own price are charged at the input price (README).
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

MAX_BYTES = 64 * 1024
PRICE_KEYS = ("input_per_mtok", "output_per_mtok", "cache_read_per_mtok", "cache_write_per_mtok")
ENTRY_KEYS = {"provider", "model", "host_class", *PRICE_KEYS, "note"}
HOST_CLASSES = ("loopback", "private", "public", "api.anthropic.com", "api.openai.com")
CORE_PROVIDERS = ("openai", "anthropic")


def providers() -> tuple[str, ...]:
    """0.1.9: the core's `--style` names (`known_values()["api_styles"]`, core 0.48.0), else the two of older cores.
    Read when a table is validated (never at import: the plugin loader may still be running)."""
    try:
        from modellens.plugin_api import known_values
        styles = known_values().get("api_styles")
    except Exception:          # an older core, or a broken table elsewhere: the two styles every core has
        return CORE_PROVIDERS
    if isinstance(styles, list) and styles and all(isinstance(x, str) for x in styles):
        return tuple(styles)
    return CORE_PROVIDERS


TEMPLATE = """# mll-cost price table (template). Fill in prices you copied from your provider, with the date and source.
# mll never fetches prices and ships none: until you add an entry, estimates say "no price on file" and
# `--max-cost` refuses to start (it cannot check a cap without a price).
version: 1
currency: USD
as_of: null        # YYYY-MM-DD: when you copied these prices
source: null       # where they came from (a URL, "provider console")
prices: []
# Examples of the shape only (no real prices):
#  - {provider: anthropic, model: claude-haiku-4-5-20251001, input_per_mtok: <USD>, output_per_mtok: <USD>}
#  - {provider: openai, model: "gpt-4o-*", input_per_mtok: <USD>, output_per_mtok: <USD>, cache_read_per_mtok: <USD>}
#  - provider is the probe's --style: openai, anthropic, responses, gemini, ollama, tgi or llamacpp
# A local server is unpriced like any other (a localhost gateway may forward to a paid API). To count it as free:
#  - {host_class: loopback, input_per_mtok: 0, output_per_mtok: 0}
"""

CONFIG_TEMPLATE = """# mll-cost settings.
version: 1
confirm_above_usd: 0.05        # the interactive shell asks before a run estimated above this
confirm_above_requests: 30     # without a price: asks when a run to a public API may send more requests than this
monthly_budget_usd: null       # the share of your API budget mll may use; warnings only
                               # (set it when the budget is shared with other use)
warn_at_fraction: 0.8          # warn when month-to-date (+ the next run) passes this share of the budget
"""


class TableError(ValueError):
    pass


@dataclass
class Entry:
    provider: str | None
    model: str | None
    host_class: str | None
    prices: dict


@dataclass
class Table:
    as_of: str | None
    source: str | None
    entries: list[Entry]


def _no_aliases(text: str) -> None:
    for ev in yaml.parse(text, Loader=yaml.SafeLoader):
        if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None):
            raise TableError("YAML anchors and aliases are not allowed")


def read_yaml(path: Path) -> Any:
    if path.is_symlink() or path.parent.is_symlink():
        raise TableError(f"{path} or its folder is a symlink: refused")
    raw = path.read_bytes()
    if len(raw) > MAX_BYTES:
        raise TableError(f"{path} is over {MAX_BYTES // 1024} KB")
    text = raw.decode("utf-8")
    _no_aliases(text)
    return yaml.safe_load(text)


def _price(v: Any, where: str) -> float:
    try:
        ok = not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v)) and v >= 0
    except OverflowError:                       # review F7: a 400-digit integer
        ok = False
    if not ok:
        raise TableError(f"{where}: a price must be a finite number >= 0 (USD per million tokens)")
    return float(v)


def validate(doc: Any) -> Table:
    if not isinstance(doc, dict) or set(doc) - {"version", "currency", "as_of", "source", "prices"}:
        raise TableError("top level must hold version, currency, as_of, source, prices only")
    if doc.get("version") != 1:
        raise TableError("version must be 1")
    if doc.get("currency", "USD") != "USD":
        raise TableError("currency must be USD")
    as_of = doc.get("as_of")
    if as_of is not None:
        try:
            _dt.date.fromisoformat(str(as_of))
        except ValueError:
            raise TableError(f"as_of must be YYYY-MM-DD, got {as_of!r}") from None
    src = doc.get("source")
    if src is not None and not isinstance(src, str):
        raise TableError("source must be text")
    rows = doc.get("prices") or []
    if not isinstance(rows, list):
        raise TableError("prices must be a list")
    entries, seen, provs = [], set(), providers()
    for i, r in enumerate(rows):
        where = f"prices[{i}]"
        if not isinstance(r, dict) or set(r) - ENTRY_KEYS:
            raise TableError(f"{where}: unknown key(s) {sorted(set(r) - ENTRY_KEYS) if isinstance(r, dict) else ''}")
        hc, model, prov = r.get("host_class"), r.get("model"), r.get("provider")
        if (hc is None) == (model is None):
            raise TableError(f"{where}: give either model (with provider) or host_class")
        if hc is not None and hc not in HOST_CLASSES:
            raise TableError(f"{where}: host_class must be one of {', '.join(HOST_CLASSES)}")
        if model is not None and (not isinstance(model, str) or not model or prov not in provs):
            raise TableError(f"{where}: model must be text and provider one of {', '.join(provs)}")
        if "input_per_mtok" not in r or "output_per_mtok" not in r:
            raise TableError(f"{where}: input_per_mtok and output_per_mtok are required")
        prices = {k: _price(r[k], f"{where}.{k}") for k in PRICE_KEYS if k in r}
        key = (prov, model, hc)
        if key in seen:
            raise TableError(f"{where}: duplicate entry for {model or hc}")
        seen.add(key)
        entries.append(Entry(prov, model, hc, prices))
    return Table(str(as_of) if as_of is not None else None, src, entries)


def load(path: Path) -> Table:
    if not path.exists():
        raise TableError(f"no price table at {path} (`mll cost init` writes a template)")
    try:
        return validate(read_yaml(path))
    except (yaml.YAMLError, UnicodeDecodeError, ValueError, RecursionError, OverflowError) as exc:
        if isinstance(exc, TableError):
            raise
        raise TableError(f"{path}: {type(exc).__name__}: {str(exc)[:200]}") from None   # review F7


def lookup(table: Table, provider: str, model: str | None, host_class: str | None) -> tuple[dict | None, str]:
    """(prices, reason). prices None means no price; reason says why or which entry applied."""
    for e in table.entries:
        if e.host_class and e.host_class == host_class:
            return e.prices, f"host class {host_class}"
    if not model:
        return None, "model unknown until the listing; no price"
    exact = [e for e in table.entries if e.model == model and e.provider == provider]
    if exact:
        return exact[0].prices, f"{provider}/{model}"
    globs = [e for e in table.entries if e.model and e.provider == provider and any(c in e.model for c in "*?[")
             and fnmatch.fnmatchcase(model, e.model)]
    if not globs:
        return None, f"no price on file for {provider}/{model}"
    best = max(len(e.model) for e in globs)
    top = [e for e in globs if len(e.model) == best]
    if len(top) > 1:
        return None, f"ambiguous prices for {provider}/{model}: {', '.join(e.model for e in top)}"
    return top[0].prices, f"{provider}/{top[0].model}"


def cost(prices: dict, provider: str, inp: int, out: int, cache_read: int = 0, cache_write: int = 0) -> float:
    """USD for one request as the API reported it. OpenAI `prompt_tokens` include cached ones; Anthropic's
    `input_tokens` exclude them (review m2). 0.1.9: every style but Anthropic reports cached tokens inside its input
    count (Responses `input_tokens`, Gemini `promptTokenCount`; ollama/TGI/llama.cpp report none), so only Anthropic
    adds them on top."""
    pin, pout = prices["input_per_mtok"], prices["output_per_mtok"]
    pcr, pcw = prices.get("cache_read_per_mtok", pin), prices.get("cache_write_per_mtok", pin)
    if provider != "anthropic":
        uncached = max(0, inp - cache_read)
        return (uncached * pin + cache_read * pcr + out * pout) / 1e6
    return (inp * pin + cache_read * pcr + cache_write * pcw + out * pout) / 1e6


@dataclass
class Config:
    confirm_above_usd: float = 0.05
    confirm_above_requests: int = 30
    monthly_budget_usd: float | None = None
    warn_at_fraction: float = 0.8


def load_config(path: Path) -> Config:
    if not path.exists():
        return Config()
    try:
        doc = read_yaml(path) or {}
    except (yaml.YAMLError, UnicodeDecodeError, ValueError, RecursionError, OverflowError) as exc:
        if isinstance(exc, TableError):
            raise
        raise TableError(f"{path}: {type(exc).__name__}: {str(exc)[:200]}") from None
    known = {"version", "confirm_above_usd", "confirm_above_requests", "monthly_budget_usd", "warn_at_fraction"}
    if not isinstance(doc, dict) or set(doc) - known:
        raise TableError(f"{path}: unknown key(s)")
    c = Config()
    for k in ("confirm_above_usd", "monthly_budget_usd"):
        if doc.get(k) is not None:
            setattr(c, k, _price(doc[k], f"{path.name}.{k}"))
    v = doc.get("confirm_above_requests", c.confirm_above_requests)
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise TableError(f"{path.name}.confirm_above_requests must be an integer >= 0")
    c.confirm_above_requests = v
    f = doc.get("warn_at_fraction", c.warn_at_fraction)
    if isinstance(f, bool) or not isinstance(f, (int, float)) or not 0 < f <= 1:
        raise TableError(f"{path.name}.warn_at_fraction must be in (0, 1]")
    c.warn_at_fraction = float(f)
    return c
