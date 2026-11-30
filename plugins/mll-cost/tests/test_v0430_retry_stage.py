# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.43.0 (review M4): the core's `retry after` stage (0..4 retries after a 429) is
priced as the run's largest chat request, so a `--max-cost` cap never fails open; no change in mll-cost itself."""
from __future__ import annotations

from mll_cost import estimate
from modellens import plugin_api
from modellens.detectors import endpoint as ep


def plan(stages, provider="openai", command="probe"):
    return plugin_api.RequestPlan(command=command, provider=provider, model="m", host_class="public",
                                  key_alias="k", stages=tuple(stages))


def test_retry_stage_adds_four_of_the_largest_request():
    for style in ("openai", "anthropic"):
        st = ep.probe_stages(True, style)
        rs = next(s for s in st if s.name == ep.RETRY_STAGE)
        without = estimate.bounds(plan([s for s in st if s.name != ep.RETRY_STAGE], style))
        with_ = estimate.bounds(plan(st, style))
        biggest = max(len(p.encode()) for s in st if s.name.startswith(ep.RETRY_STAGES) for p in s.prompts)
        out = ep.GUARDRAIL_CAP + (ep.THINKING_HEADROOM if style == "anthropic" else 0)
        if style == "openai":                           # an Anthropic listing pages: no request maximum
            assert with_.requests_hi - without.requests_hi == ep.RETRY_BUDGET
        assert with_.in_hi - without.in_hi == ep.RETRY_BUDGET * (biggest + estimate.TEMPLATE_ALLOWANCE)
        assert with_.out_hi - without.out_hi == ep.RETRY_BUDGET * out == ep.RETRY_BUDGET * rs.max_output_tokens
        assert (with_.requests_lo, with_.in_lo, with_.out_lo) == (without.requests_lo, without.in_lo, without.out_lo)


def test_drift_retry_stage_priced():
    st = ep.drift_stages("openai")
    with_ = estimate.bounds(plan(st, command="drift"))
    without = estimate.bounds(plan(st[:-1], command="drift"))
    assert st[-1].name == ep.RETRY_STAGE and with_.out_hi - without.out_hi == ep.RETRY_BUDGET


def test_the_no_price_question_does_not_count_the_retry_stage():
    from mll_cost import core
    st = ep.probe_stages(True, "openai")
    assert core._token_requests_max(plan(st)) == core._token_requests_max(plan([s for s in st
                                                                              if s.name != ep.RETRY_STAGE]))
