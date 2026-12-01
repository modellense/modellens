# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.8 (core): ledger rows for traffic mll did not send (`plugin_api.passive_record`,
the record's own `host_class`), and the read-only `read_api` (`READ_API = 1`, `cost_of`). Fictional prices only."""
from __future__ import annotations

import pytest
import yaml

import mll_cost
from mll_cost import core, ledger
from modellens import plugin_api, plugins
from modellens.service import ModelLens

KEY = "sk-cost-passive-SENTINEL-0123456789"
FICTIONAL = {"input_per_mtok": 1.0, "output_per_mtok": 2.0, "cache_read_per_mtok": 0.5}


def write_prices(entries):
    p = core.paths()["prices"]
    p.write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": "2026-12-01", "source": "test fixture",
                                 "prices": entries}))


def test_passive_rows_use_the_record_host_class():
    assert "cost" in [p.name for p in plugins.active()]
    for path, hc in (("/v1/chat/completions", "loopback"), ("/v1/messages", "api.anthropic.com")):
        plugin_api.passive_record("proxy", provider="openai", model="test-model", key=KEY, host_class=hc,
                                  method="POST", path=path, status=200,
                                  usage={"input_tokens": 100, "output_tokens": 10})
    rows = ledger.rows(core.paths()["ledger"], ledger.this_month())
    assert [(r["command"], r["host_class"]) for r in rows] == [("proxy", "loopback"), ("proxy", "api.anthropic.com")]
    assert rows[0]["input_tokens"] == 100 and rows[0]["key_alias"].startswith("key-")
    for name in ("ledger.sqlite", "ledger.sqlite-wal"):
        f = core.paths()["dir"] / name
        if f.exists():
            assert KEY.encode() not in f.read_bytes()


def test_setup_state_keeps_ready_and_adds_read_api(tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    st = lens.ext["cost"]
    assert st == {"ready": True} and st["ready"] is True and st.get("ready") is True
    ra = st.read_api()
    assert ra.READ_API == 1 and callable(ra.cost_of)


def test_cost_of_is_read_only_and_explains(tmp_path):
    ra = mll_cost.plugin.setup(ModelLens(tmp_path / "db.sqlite", tmp_path / "out")).read_api()
    usage = {"input_tokens": 1_000_000, "output_tokens": 500_000, "cache_read_tokens": 0, "cache_write_tokens": None}
    usd, why = ra.cost_of("openai", "test-model", "public", usage)
    assert usd is None and "price table" in why
    assert not core.paths(create=False)["dir"].exists()           # never creates the cost folder
    core.paths(create=True)
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    usd, why = ra.cost_of("openai", "test-model", "public", usage)
    assert usd == pytest.approx(2.0) and "test-model" in why
    usd, why = ra.cost_of("openai", "other", "public", usage)
    assert usd is None and "no price on file" in why
    usd, why = ra.cost_of("openai", "test-model", "public", {"input_tokens": None, "output_tokens": None})
    assert usd is None and "usage" in why
