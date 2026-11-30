# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.6 (core 0.44.0): the probe's `custom prompts` stage is a want-text stage, so a
thinks-by-default Claude gets the thinking headroom on it; its placeholders price the prompts' UTF-8 bytes."""
from __future__ import annotations

from mll_cost import estimate
from modellens import plugin_api
from modellens import prompt_sets as ps
from modellens.detectors import endpoint as ep


def plan(stages, provider):
    return plugin_api.RequestPlan(command="probe", provider=provider, model="m", host_class="public",
                                  key_alias="k", stages=tuple(stages))


def test_custom_prompts_stage_gets_the_headroom_on_anthropic():
    s = ps.validate({"version": 1, "probes": [{"id": "a", "prompt": "Ünï 東京", "max_tokens": 40},
                                              {"id": "b", "prompt": "hi", "max_tokens": 10}]}, "mine")
    st = [x for x in ep.probe_stages(False, "anthropic", custom=s) if x.name.startswith(ps.STAGE + " ")]
    assert len(st) == 1 and st[0].max_output_tokens == 40
    a, o = estimate.bounds(plan(st, "anthropic")), estimate.bounds(plan(st, "openai"))
    assert a.out_hi - o.out_hi == 2 * ep.THINKING_HEADROOM
    assert o.in_hi == 2 * (len("Ünï 東京".encode()) + estimate.TEMPLATE_ALLOWANCE)
