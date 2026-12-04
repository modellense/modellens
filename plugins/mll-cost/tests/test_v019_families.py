# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.9 (core and 11): the five new API styles. A price row may name any core
`--style` (`known_values["api_styles"]`); thinking headroom for every thinking style; usage of every family's reply
shape lands in the ledger; cached tokens never counted twice. Prices are fictional fixture values."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

import mll_cost
from mll_cost import core, estimate, ledger, prices
from modellens import plugin_api
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[3]
FICTIONAL = {"input_per_mtok": 1.0, "output_per_mtok": 2.0, "cache_read_per_mtok": 0.5}
STYLES = ("openai", "anthropic", "responses", "gemini", "ollama", "tgi", "llamacpp")
KEY = "sk-cost-families-SENTINEL-0123456789"
FAMILIES = {"responses": ("/v1", "gpt-5-mini"), "gemini": ("/v1beta", "gemini-2.5-flash"),
            "ollama": ("", "qwen2.5:0.5b"), "tgi": ("", "Qwen2.5-0.5B-Instruct"), "llamacpp": ("", "qwen")}


def _server():
    if "mll_test_server" not in sys.modules:
        spec = importlib.util.spec_from_file_location("mll_test_server", ROOT / "scripts" / "test_server.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["mll_test_server"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["mll_test_server"]


class Stub:
    def __init__(self, mode):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode))

    def __call__(self, method, url, headers, body, **kw):
        r = self.c.request(method, url[len("http://testserver"):], headers=headers, json=body, follow_redirects=False)
        raw, cut = ep.read_capped([r.content])
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)


def write_prices(entries):
    p = core.paths(create=True)["prices"]
    p.write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": "2026-12-05", "source": "test fixture",
                                 "prices": entries}))


def plan(provider, stages, model="gemini-2.5-flash", host="public"):
    return plugin_api.RequestPlan(command="probe", provider=provider, model=model, host_class=host, key_alias="key-x",
                                  stages=tuple(stages), options={"cost": {"max_cost": None}}, confirm=None,
                                  part=(1, 1), listed_price=None, plan_only=True)


def test_providers_are_the_core_styles():
    assert plugin_api.known_values()["api_styles"] == list(STYLES)
    assert prices.providers() == STYLES
    for s in STYLES:
        prices.validate({"version": 1, "prices": [{"provider": s, "model": "m", **FICTIONAL}]})
    with pytest.raises(prices.TableError, match="gemini"):
        prices.validate({"version": 1, "prices": [{"provider": "vertex", "model": "m", **FICTIONAL}]})


def test_a_gemini_price_row_prices_a_plan_and_no_row_is_unpriced():
    st = [plugin_api.PlannedStage("identity", 1, 2, ("Who are you?",), 64)]
    out = mll_cost.plugin.before_requests(plan("gemini", st))
    assert out["priced"] is False and out["usd"] is None and out["why_unpriced"]
    write_prices([{"provider": "openai", "model": "gemini-2.5-flash", **FICTIONAL}])      # another style's row
    assert mll_cost.plugin.before_requests(plan("gemini", st))["priced"] is False
    write_prices([{"provider": "gemini", "model": "gemini-2.5-*", **FICTIONAL}])
    out = mll_cost.plugin.before_requests(plan("gemini", st))
    assert out["priced"] is True and 0 < out["usd"][0] <= out["usd"][1]


def test_thinking_headroom_for_every_thinking_style():
    assert estimate.thinking_styles() == ("anthropic", "responses", "gemini", "ollama")
    st = [plugin_api.PlannedStage("identity", 1, 1, ("Who are you?",), 64)]
    h = ep.THINKING_HEADROOM
    for s in STYLES:
        e = estimate.bounds(plan(s, st))
        assert e.out_hi == 64 + (h if s in estimate.thinking_styles() else 0), s


@pytest.mark.parametrize("style", ["openai", "responses", "gemini", "ollama", "tgi", "llamacpp"])
def test_cached_tokens_are_inside_the_input_count_except_anthropic(style):
    # 1000 input tokens of which 400 cached: 600 × 1.0 + 400 × 0.5 = 800 µUSD; Anthropic adds them on top.
    assert prices.cost(FICTIONAL, style, 1000, 0, cache_read=400) == pytest.approx(800 / 1e6)
    assert prices.cost(FICTIONAL, "anthropic", 1000, 0, cache_read=400) == pytest.approx(1200 / 1e6)


@pytest.mark.parametrize("style", sorted(FAMILIES))
def test_usage_of_every_family_lands_in_the_ledger(style, tmp_path):
    write_prices([{"provider": style, "model": "*", **FICTIONAL}])
    base, model = FAMILIES[style]
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        lens.probe("http://testserver" + base, model, style, api_key=KEY, guardrails=False,
                   transport=Stub("family-" + style))
    finally:
        lens.close()
    rows = [r for r in ledger.rows(core.paths()["ledger"], ledger.this_month()) if r["method"] == "POST"]
    assert rows and {r["provider"] for r in rows} == {style}
    assert all(r["input_tokens"] and r["output_tokens"] for r in rows if r["status"] == 200), rows
    for name in ("ledger.sqlite", "ledger.sqlite-wal"):
        f = core.paths()["dir"] / name
        if f.exists():
            assert KEY.encode() not in f.read_bytes()
