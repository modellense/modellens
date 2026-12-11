# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Owner item 2 (2026-12-11): the suites run with MODELLENS_TEST_LEVELS_AS_RARITY=1 (older goldens keep 0.59.0's meaning
of a level); these tests drop it and run representative probe, drift and Probe all commands at the shipped default (every
level runs every check), with the key rules asserted on what was really sent."""
from __future__ import annotations

import json

import pytest

from modellens import keys, plugin_api
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI
from test_v0340_parallel import Fleet
from test_v0600_ladder import ANON, KM, KO, LOC, M, OA, auths, profiles, run


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.delenv(ep.LEVELS_AS_RARITY_ENV, raising=False)       # the shipped default
    for var, _names in keys.VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv(keys.ENV, raising=False)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")


def test_default_level_is_every_check():
    assert ep.checks_level(0) == ep.FULL_LEVEL and ep.checks_level(None) == ep.FULL_LEVEL


def _stages(r):
    return {s["name"] for t in json.loads(r.stdout)["targets"] for s in t["stages"]}


def test_probe_at_the_default_plans_every_check_and_keys_go_only_to_their_origins(tmp_path, monkeypatch):
    f = Fleet({(OA, M): FakeAPI(served=M), (ANON, M): FakeAPI(served=M), (LOC, M): FakeAPI(served=M)})
    env = {"OPENAI_API_KEY": KO, keys.ENV: KM}
    r = run(tmp_path, ["probe", OA, "--model", M, "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    assert {"models", "sampling check", "api routes"} <= _stages(r)     # level 2+ stages at level 0
    tf = tmp_path / "t.txt"
    tf.write_text(f"{OA} {M}\n{ANON} {M}\n{LOC} {M}\n", encoding="utf-8")
    r = run(tmp_path, ["probe", "--targets", str(tf), "--no-guardrails", "--host-interval", "0"], monkeypatch, f,
            env=env)
    assert r.exit_code == 0, r.output
    assert auths(f, OA) == {None, f"Bearer {KO}"}          # tiers 0-1 anonymous, tier 2 with the vendor key
    assert auths(f, ANON) == {None} and auths(f, LOC) == {None}   # several hosts: KM to none of them
    assert KO not in r.output and KM not in r.output


def test_drift_at_the_default_runs_every_stage_with_the_bound_key_only(tmp_path, monkeypatch):
    f = Fleet({(OA, M): FakeAPI(served=M), (LOC, M): FakeAPI(served=M)})
    for u, e in ((OA, {"OPENAI_API_KEY": KO}), (LOC, {})):
        assert run(tmp_path, ["probe", u, "--model", M, "--no-guardrails"], monkeypatch, f, env=e).exit_code == 0
    env = {"OPENAI_API_KEY": KO, keys.ENV: KM}
    r = run(tmp_path, ["drift", "--all", "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    assert {"models", "sampling check"} <= _stages(r)
    f.log.clear()
    r = run(tmp_path, ["drift", "--all", "--host-interval", "0"], monkeypatch, f, env=env)
    assert r.exit_code in (0, 3), r.output
    assert auths(f, OA) == {f"Bearer {KO}"} and auths(f, LOC) == {None}


def test_probe_all_at_the_default_keys_only_bound_hosts(tmp_path, monkeypatch):
    f = Fleet({(OA, M): FakeAPI(served=M), (ANON, M): FakeAPI(served=M)})
    for u, e in ((OA, {"OPENAI_API_KEY": KO}), (ANON, {keys.ENV: KM})):
        assert run(tmp_path, ["probe", u, "--model", M, "--no-guardrails"], monkeypatch, f,
                   env=e).exit_code == 0
    monkeypatch.setenv("OPENAI_API_KEY", KO)
    monkeypatch.setenv(keys.ENV, KM)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        doc = plugin_api.probe_all(lz)
    finally:
        lz.close()
    keyed = [p for p in doc["parts"] if p.get("key_var")]
    assert [p["key_var"] for p in keyed] == ["OPENAI_API_KEY"]                 # KM is bound nowhere: no keyed part
    assert all("anonhost" not in ln for p in keyed for ln in p["lines"])
    assert len(profiles(tmp_path)) == 2
