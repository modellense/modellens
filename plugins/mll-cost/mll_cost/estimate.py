# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Token and cost bounds from a core RequestPlan.

Per request: input high = UTF-8 bytes of the prompt + TEMPLATE_ALLOWANCE, input low = ceil(characters / 6); output high
= max_output_tokens (+ the core's THINKING_HEADROOM for want-text requests in a thinking style: Anthropic; 0.1.9 also
responses, gemini, ollama), output low = 1.
Per stage: low = requests_min × low per request; high = requests_max × high input + max(requests_min × n, requests_max)
× high output. The core's stage maxima already count the temperature and thinking retries (fix: not added
twice). A stage with an unknown maximum is a GET listing (0 tokens). 0.1.11: a stage the core sends without any
credential (`keyless_stages`, e.g. the anonymous check) bills nobody: 0 tokens.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from modellens.plugin_api import endpoint

# From records, not typed from memory (tests/test_estimate.py checks it): real Claude input tokens never exceeded the
# prompt's UTF-8 bytes by more than 2 (tests/fixtures/fld/claude-v0.13.1.json); the test server adds a 20-token template and its
# proxy+7 mode 7 more. A gateway that multiplies counts (proxy-x2) is outside any bound computed beforehand.
TEMPLATE_ALLOWANCE = 27
WANT_TEXT = ("identity", "cutoff", "system prompt", "guardrails", "suite", "identity paraphrases",
             "custom prompts")                 # 0.1.6: core 0.44.0's prompt sets


def thinking_styles() -> tuple[str, ...]:
    """0.1.9: the styles whose want-text requests may get a thinking retry (core 0.48.0 `known_values()
    ["thinking_styles"]`: anthropic, responses, gemini, ollama), else Anthropic alone (older cores)."""
    try:
        from modellens.plugin_api import known_values
        v = known_values().get("thinking_styles")
    except Exception:
        return ("anthropic",)
    return tuple(v) if isinstance(v, list) and all(isinstance(x, str) for x in v) else ("anthropic",)


def keyless_stages() -> tuple[str, ...]:
    """0.1.11: the stages the core sends without any credential (core 0.54.0 `known_values()["keyless_stages"]`, e.g.
    the anonymous check); an unkeyed request bills nobody, so they carry no tokens here. Older cores: none."""
    try:
        from modellens.plugin_api import known_values
        v = known_values().get("keyless_stages")
    except Exception:
        return ()
    return tuple(v) if isinstance(v, list) and all(isinstance(x, str) for x in v) else ()


def priced_stage(s, keyless: tuple = ()) -> bool:
    """A stage that carries tokens someone pays for: a prompt or output tokens, sent with a credential."""
    return bool(s.prompts or s.max_output_tokens) and s.name not in keyless


def _want_text(name: str) -> bool:
    return name.startswith(WANT_TEXT)


@dataclass
class Estimate:
    requests_lo: int = 0
    requests_hi: int | None = 0
    in_lo: int = 0
    in_hi: int = 0
    out_lo: int = 0
    out_hi: int = 0
    notes: list = field(default_factory=list)


def bounds(plan) -> Estimate:
    e = Estimate()
    headroom = getattr(endpoint, "THINKING_HEADROOM", 0) if plan.provider in thinking_styles() else 0
    keyless = keyless_stages()
    for s in plan.stages:
        e.requests_lo += s.requests_min
        if s.requests_max is None:
            e.requests_hi = None
        elif e.requests_hi is not None:
            e.requests_hi += s.requests_max
        if not priced_stage(s, keyless):
            continue                                  # a GET listing or an unkeyed stage: no tokens billed
        prompts = s.prompts or ("",)
        hi_in = max(len(p.encode("utf-8")) for p in prompts) + TEMPLATE_ALLOWANCE
        lo_in = min(math.ceil(len(p) / 6) for p in prompts)
        out = s.max_output_tokens + (headroom if _want_text(s.name) else 0)
        n_max = s.requests_max if s.requests_max is not None else s.requests_min
        e.in_lo += s.requests_min * lo_in
        e.in_hi += n_max * hi_in
        e.out_lo += s.requests_min * (1 if s.max_output_tokens else 0)
        e.out_hi += max(s.requests_min * max(s.n, 1), n_max) * out
    if plan.command in ("evaluate", "compare"):       # review F11
        e.notes.append("system prompt not counted")
    return e


def cost_range(e: Estimate, prices: dict | None) -> tuple[float, float] | None:
    if prices is None:
        return None
    pin, pout = prices["input_per_mtok"], prices["output_per_mtok"]
    return (e.in_lo * pin + e.out_lo * pout) / 1e6, (e.in_hi * pin + e.out_hi * pout) / 1e6
