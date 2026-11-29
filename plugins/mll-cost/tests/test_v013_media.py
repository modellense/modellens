# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.3 (core plan v0.39.0 K1, AT8): a plan whose stages carry media is unpriced. Prices are fictional
fixture values for `test-model` (never real prices)."""
from __future__ import annotations

import json

import pytest
import yaml
from click.testing import CliRunner

import mll_cost
from mll_cost import core
from modellens import media, plugin_api
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"
FICTIONAL = {"input_per_mtok": 1.0, "output_per_mtok": 2.0}


def write_prices(entries):
    core.paths()["prices"].write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": "2026-11-28",
                                                      "source": "test fixture", "prices": entries}))


def plan(stages, host="public", confirm=None, options=None):
    return plugin_api.RequestPlan(command="chat", provider="openai", model="test-model", host_class=host,
                                  key_alias="key-x", stages=tuple(stages), options=options or {}, confirm=confirm)


TEXT = plugin_api.PlannedStage("chat", 1, 3, ("x" * 1024,), 64)
IMAGE = plugin_api.PlannedStage("chat", 1, 3, ("x" * 1024,), 64, media=("input:image",))


def test_k1_media_plan_is_unpriced_text_plan_unchanged(capsys):
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    doc = core.before(mll_cost.plugin, plan([TEXT], options={"cost": {}}))
    assert doc["priced"] is True and "media_unpriced" not in doc
    doc = core.before(mll_cost.plugin, plan([IMAGE], options={"cost": {}}))
    assert doc["priced"] is False and doc["media_unpriced"] is True and doc["usd"] is None
    assert "media (input:image): not estimated (no price rule)" in doc["why_unpriced"]


def test_k1_max_cost_refuses_media():
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    with pytest.raises(plugin_api.Veto, match="media has no price rule; run without --max-cost to accept"):
        core.before(mll_cost.plugin, plan([IMAGE], options={"cost": {"max_cost": 100.0}}))
    core.before(mll_cost.plugin, plan([TEXT], options={"cost": {"max_cost": 100.0}}))


def test_k1_confirm_takes_the_no_price_path_naming_media():
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    asked = []
    with pytest.raises(plugin_api.Veto, match="not confirmed"):
        core.before(mll_cost.plugin, plan([IMAGE], confirm=lambda q: asked.append(q) or False))
    assert asked and "media (input:image)" in asked[0] and "$" not in asked[0]
    core.before(mll_cost.plugin, plan([TEXT], confirm=lambda q: pytest.fail("a cheap text plan is not asked")))
    core.before(mll_cost.plugin, plan([IMAGE], host="loopback", confirm=lambda q: pytest.fail("local: not asked")))


def _run(args, api, monkeypatch, tmp_path):
    from modellens import cli
    monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


@pytest.mark.parametrize("extra", [["--attach", "PNG"], ["--attach-kinds", "image"], ["--audio-out"]])
def test_k1_chat_with_media_and_max_cost_refused_with_zero_requests(tmp_path, monkeypatch, extra):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    api = FakeAPI()
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, _ = lens.probe(URL, "m", "openai", guardrails=False, transport=api)
    lens.close()
    api.log.clear()
    f = tmp_path / "pic.png"
    f.write_bytes(media.PROBE_PNG)
    extra = [str(f) if a == "PNG" else a for a in extra]
    r = _run(["chat", p.id, "-m", "hi", "--no-log", "--max-cost", "100", *extra], api, monkeypatch, tmp_path)
    assert r.exit_code == 1 and "media has no price rule" in r.output, r.output
    assert api.log == []
    r = _run(["chat", p.id, "-m", "hi", "--no-log", "--max-cost", "100"], api, monkeypatch, tmp_path)
    assert r.exit_code == 0, r.output                       # text only: unchanged


def test_k1_plan_only_line_and_document(tmp_path, monkeypatch):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    api = FakeAPI()
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, _ = lens.probe(URL, "m", "openai", guardrails=False, transport=api)
    lens.close()
    api.log.clear()
    r = _run(["chat", p.id, "--plan-only", "--audio-out"], api, monkeypatch, tmp_path)
    assert r.exit_code == 0, r.output
    assert "media (output:audio): not estimated (no price rule)" in r.output
    r = _run(["chat", p.id, "--plan-only", "--json", "--audio-out"], api, monkeypatch, tmp_path)
    doc = json.loads(r.stdout)
    cost = doc["plugins"]["cost"]
    assert cost["priced"] is False and cost["media_unpriced"] is True
    assert doc["targets"][0]["stages"][0]["media"] == ["output:audio"] and api.log == []
