# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.11 (core 0.54.0 train): the anonymous check is sent without any credential, so it bills
nobody: its plan stages (`anonymous check`, `free:anonymous-check`; core `known_values["keyless_stages"]`) carry no
tokens in the estimate, a `--max-cost` cap never refuses a check-only part on an unpriced host, and its request never
reaches the ledger (core `hooks.unrecorded`). Fake transports only: no network."""
from __future__ import annotations

import pytest

import mll_cost
from mll_cost import core, estimate, ledger
from modellens import chatcheck, drift, hooks, plugin_api, plugins
from modellens import free as fr
from modellens.detectors import endpoint as ep

CAP = {"cost": {"max_cost": 0.01}}


def plan(stages, command="drift", host="public", options=None, part=(1, 1)):
    return plugin_api.RequestPlan(command=command, provider="openai", model="m", host_class=host, key_alias="no-key",
                                  stages=tuple(stages), options=options or {}, part=part)


def free_stage():
    return hooks.stage(chatcheck.FREE_STAGE, 2, 2, [fr.CHECK_PROMPT], fr.CHECK_MAX_TOKENS)


def test_core_names_the_keyless_stages():
    ks = plugin_api.known_values()["keyless_stages"]
    assert chatcheck.STAGE in ks and chatcheck.FREE_STAGE in ks
    assert estimate.keyless_stages() == tuple(ks)


@pytest.mark.parametrize("stage", [drift.chat_stage, free_stage])
def test_a_check_only_part_is_token_free_and_a_cap_never_refuses_it(stage):
    p = plan([stage()], options=CAP)                 # no price table at all: an unpriced public host
    e = estimate.bounds(p)
    assert (e.in_hi, e.out_hi) == (0, 0) and e.requests_hi == p.requests_max
    res = core.before(mll_cost.plugin, p)            # no Veto
    assert res["priced"] is True and res["usd"] == [0.0, 0.0] and res["token_free"] is True


def test_drift_every_parts_price_the_drift_stages_only():
    st = list(ep.drift_stages("openai"))
    with_check = estimate.bounds(plan(st + [drift.chat_stage()]))
    without = estimate.bounds(plan(st))
    assert (with_check.in_hi, with_check.out_hi, with_check.in_lo, with_check.out_lo) == \
        (without.in_hi, without.out_hi, without.in_lo, without.out_lo)
    assert core._token_requests_max(plan(st + [drift.chat_stage()])) == core._token_requests_max(plan(st))
    # a sweep: one keyed part on a priced host + one check-only part on an unpriced one, under a cap
    core.paths()["prices"].parent.mkdir(parents=True, exist_ok=True)
    core.paths()["prices"].write_text(
        "version: 1\ncurrency: USD\nas_of: '2026-12-08'\nsource: test fixture\nprices:\n"
        "  - {host_class: loopback, input_per_mtok: 0.01, output_per_mtok: 0.01}\n")
    opts = {"cost": {"max_cost": 1.0}}
    assert core.before(mll_cost.plugin, plan(st + [drift.chat_stage()], host="loopback", options=opts,
                                             part=(1, 2))) is None
    res = core.before(mll_cost.plugin, plan([drift.chat_stage()], host="public", options=opts, part=(2, 2)))
    assert res["priced"] is True and res["usd"][1] <= 1.0


class Reply:
    def __init__(self):
        self.calls = 0

    def __call__(self, method, url, headers, body, **kw):
        self.calls += 1
        return 200, {}, {"model": "m", "choices": [{"message": {"content": "MLL"}, "finish_reason": "length"}],
                         "usage": {"prompt_tokens": 12, "completion_tokens": 1, "cost": 0}}


def test_the_check_never_reaches_the_ledger():
    assert "cost" in [p.name for p in plugins.active()]
    tr = Reply()
    res = chatcheck.send(chatcheck.client("http://127.0.0.1:9/v1", "m", "openai", tr))
    assert res["outcome"] == "answered" and tr.calls == 1
    lp = core.paths(create=False)["ledger"]
    assert not lp.exists() or ledger.rows(lp, ledger.this_month()) == []
    # control: the same unkeyed request outside the check is still a record (the ledger works here)
    c = chatcheck.client("http://127.0.0.1:9/v1", "m", "openai", tr)
    c._http_send("POST", "/chat/completions", fr.check_body("m"), "control", follow=False, auth=False, kept=False)
    rows = ledger.rows(core.paths()["ledger"], ledger.this_month())
    assert len(rows) == 1 and rows[0]["input_tokens"] == 12
