# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.60.0: `--intensity` no longer caps the checks. Level 0 (the default) plans exactly what level 9
planned in 0.59.0; 1-9 plan the same today. Keyed paid requests are always in the plan. The suites run with
MODELLENS_TEST_LEVELS_AS_RARITY=1 (the 0.59.0 meaning, for older goldens); these tests compare both meanings."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, keys, plugin_api
from modellens import service_probes as sp
from modellens.detectors import endpoint as ep

URL = "http://ladderhost:1/v1"          # one label: public for the key rules, no host-details stage
M = "gpt-4o-2024-08-06"
KEY = "mll-intensity-test-0123456789"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    for var, _names in keys.VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")


def plan(tmp_path, monkeypatch, args, legacy: bool, key: str | None = KEY) -> dict:
    if legacy:
        monkeypatch.setenv(ep.LEVELS_AS_RARITY_ENV, "1")
    else:
        monkeypatch.delenv(ep.LEVELS_AS_RARITY_ENV, raising=False)
    env = {keys.ENV: key} if key else {}
    if not key:
        monkeypatch.delenv(keys.ENV, raising=False)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args, "--plan-only", "--json"], env=env)
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)


def stages(doc) -> list:
    return [t["stages"] for t in doc["targets"]]


@pytest.mark.parametrize("extra", [[], ["--style", "anthropic"], ["--no-key"]])
def test_level_0_plans_what_level_9_planned_in_0590(tmp_path, monkeypatch, extra):
    base = ["probe", URL, "--model", M, *extra]
    want = plan(tmp_path, monkeypatch, [*base, "--intensity", "9"], legacy=True)
    for level in ("0", "4", "9"):
        assert stages(plan(tmp_path, monkeypatch, [*base, "--intensity", level], legacy=False)) == stages(want)
    assert stages(plan(tmp_path, monkeypatch, base, legacy=False)) == stages(want)          # the default is 0


def test_keyed_paid_requests_are_always_in_the_plan(tmp_path, monkeypatch):
    doc = plan(tmp_path, monkeypatch, ["probe", URL, "--model", M], legacy=False)
    st = {s["name"]: s for s in doc["targets"][0]["stages"]}
    n = len(sp.select(sp.load(), 9, "openai", []))
    assert st["service probes"]["requests_max"] >= n > 0
    assert {"keyless", "api routes"} <= set(st)
    assert doc["targets"][0]["credentials"]["sent"] is True
    keyed = sum(s["requests_max"] or 0 for s in doc["targets"][0]["stages"] if s["credentials"] == "key")
    assert keyed >= n                                   # every keyed request is counted before anything is sent


def test_drift_default_runs_every_check(tmp_path, monkeypatch):
    from modellens.refine import build_profile
    from modellens.schemas import Evidence, Target
    from modellens.service import ModelLens
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = build_profile(Target(kind="endpoint", location=URL, model_hint=M, api_style="openai"),
                      [Evidence(field="deployment.sigprobe_intensity", value=0, confidence=0.9, source="drift:check"),
                       Evidence(field="deployment.served_model", value=M, confidence=0.9,
                                source="endpoint:response.model")])
    lz.store.save(p)
    lz.close()
    want = plan(tmp_path, monkeypatch, ["drift", p.id, "--intensity", "9"], legacy=True)
    got = plan(tmp_path, monkeypatch, ["drift", p.id], legacy=False)          # stored 0 reads as full
    assert stages(got) == stages(want)


def test_one_table_describes_the_levels():
    levels = plugin_api.intensity_levels()
    assert list(levels) == [str(n) for n in range(10)]
    assert levels["0"].startswith("every check")
    assert all("reserved" in levels[str(n)] for n in range(1, 10))
    assert plugin_api.known_values()["intensity_levels"] == levels
    assert ep.checks_level(0) == ep.FULL_LEVEL or ep.checks_level(0) == 0      # the suite's env decides
