# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.30.0 acceptance: drift sweeps (--all/--provider,
--repeat/--jitter, --prune), `mll triage`, and the `direction_ablation` diff label."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

import numpy as np
import pytest
from click.testing import CliRunner

from modellens import cli, drift, forensics, plugin_api, plugins, refine, tensorio
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI, make_model

sys.path.insert(0, str(Path(__file__).parent))
import stub_harness as rc  # noqa: E402

HOST_A, HOST_B = "http://127.0.0.1:1/v1", "http://127.0.0.2:1/v1"
NF = {"error": {"message": "The model `{m}` does not exist", "code": "model_not_found"}}


class Fleet:
    """Several FakeAPI deployments behind two hosts; the listing of a host names the models it serves."""

    def __init__(self, apis: dict):
        self.apis, self.log, self.retired = dict(apis), [], set()

    def __call__(self, method, url, headers, body):
        u = urlsplit(url)
        host = f"{u.scheme}://{u.netloc}/v1"
        self.log.append((host, method, url, body))
        if url.endswith("/models"):
            return 200, {}, {"data": [{"id": m} for (h, m) in self.apis if h == host]}
        model = (body or {}).get("model")
        if (host, model) in self.retired:
            msg = NF["error"]["message"].replace("{m}", str(model))
            return 404, {}, {"error": {"message": msg, "code": "model_not_found"}}
        return self.apis[(host, model)](method, url, headers, body)


def _fleet(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    apis = {(HOST_A, "gpt-4o-2024-08-06"): FakeAPI(served="gpt-4o-2024-08-06"),
            (HOST_A, "gpt-4o-mini"): FakeAPI(served="gpt-4o-mini"),
            (HOST_B, "gpt-4o-2024-08-06"): FakeAPI(served="gpt-4o-2024-08-06"),
            (HOST_B, "gpt-4.1"): FakeAPI(served="gpt-4.1")}
    fleet = Fleet(apis)
    pids = {}
    for (host, model) in apis:
        p, _ = lz.probe(host, model, transport=fleet, guardrails=False)
        pids[(host, model)] = p.id
    return lz, fleet, pids


def _cli(db, args, monkeypatch=None, transport=None):
    if transport is not None:
        monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(db), *args])


# ---------------------------------------------------------------- A1: sweep over a fleet

def test_A1_sweep_finds_exactly_the_known_changes(tmp_path, monkeypatch):
    lz, fleet, pids = _fleet(tmp_path)
    lz.close()
    fleet.apis[(HOST_A, "gpt-4o-mini")] = FakeAPI(served="gpt-4o-mini-2025-01-01")        # changed
    fleet.retired.add((HOST_B, "gpt-4.1"))                                                # retired
    waits = []
    monkeypatch.setattr(drift, "SLEEP", waits.append)
    fleet.log.clear()
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "0"], monkeypatch, fleet)
    assert r.exit_code == 4, r.output                                 # worst of 1 > 4 > 3 > 0
    lines = [ln for ln in r.output.splitlines() if ln.startswith("  ") and ln.split()[0] in pids.values()]
    assert len(lines) == 4                                           # one line per profile
    by = {ln.split()[0]: ln for ln in lines}
    assert "drift: served id" in by[pids[(HOST_A, "gpt-4o-mini")]]
    assert by[pids[(HOST_B, "gpt-4.1")]].endswith("not served")
    for k in ((HOST_A, "gpt-4o-2024-08-06"), (HOST_B, "gpt-4o-2024-08-06")):
        assert by[pids[k]].endswith("no drift")
    assert [ln.split()[0] for ln in lines] == sorted(pids.values())   # sorted by ID
    assert not waits                                                  # --host-interval 0
    rj = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "0", "--json"], monkeypatch, fleet)
    doc = json.loads(rj.output)
    assert rj.exit_code == 4 and len(doc["rows"]) == 4 and doc["code"] == 4


# ---------------------------------------------------------------- A2: one guard over every part

def test_A2_over_budget_sweep_refused_before_any_request_and_plan_only_shows_every_part(tmp_path, monkeypatch):
    lz, fleet, pids = _fleet(tmp_path)
    lz.close()

    class Budget:                       # mll-cost's rule in miniature: decides on the total over the parts
        name, version, api = "budget", "1", 2
        seen: list = []

        def before_requests(self, plan):
            self.seen.append(plan.part)
            if plan.part[0] == plan.part[1]:
                raise plugin_api.Veto("the total over every part is over the budget")
    b = Budget()
    monkeypatch.setattr(plugins, "active", lambda: [b])
    fleet.log.clear()
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "0", "--repeat", "2"], monkeypatch, fleet)
    assert r.exit_code == 1 and "refused by plugin budget" in r.output
    assert fleet.log == []                                           # 0 requests
    assert b.seen == [(i, 8) for i in range(1, 9)]                   # 4 profiles x 2 repeats, guarded once
    monkeypatch.setattr(plugins, "active", lambda: [])
    rp = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--plan-only", "--json"], monkeypatch, fleet)
    doc = json.loads(rp.output)
    assert rp.exit_code == 0 and [t["part"] for t in doc["targets"]] == [[i, 4] for i in range(1, 5)]
    one = json.loads(_cli(tmp_path / "db.sqlite", ["drift", sorted(pids.values())[0], "--plan-only", "--json"],
                          monkeypatch, fleet).output)["targets"][0]
    assert {k: v for k, v in doc["targets"][0].items() if k != "part"} == {k: v for k, v in one.items() if k != "part"}
    assert fleet.log == []


# ---------------------------------------------------------------- A3: --repeat against a 1-in-5 swap

def test_A3_repeat_reports_one_of_five_and_keeps_the_baseline(tmp_path, monkeypatch):
    log: list = []
    stub = rc.stub("swap-1in5", log)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, _ = lz.probe("http://testserver/v1", "qwen2.5-0.5b-instruct", transport=stub, guardrails=False)
    served_before = [e.value for e in lz.get(p.id).evidence if e.source == "endpoint:response.model"]
    n_hist = len(lz.store.history_profiles(p.id))
    lz.close()
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-test-a3")   # v0.34.0: a remote host with no key = listing only
    # v0.69.1: `testserver` over plain http is a LAN name, so its key is asked for
    r = _cli(tmp_path / "db.sqlite", ["drift", p.id, "--repeat", "5", "--auth", "key"], monkeypatch, stub)
    assert r.exit_code == 3, r.output
    assert "served id: changed in 1 of 5 compared (5 run)" in r.output
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    q = lz.get(p.id)
    assert [e.value for e in q.evidence if e.source == "endpoint:response.model"] == served_before   # baseline kept
    assert q.get("deployment.drift_intermittent") == {"served id": "1/5"}
    assert len(lz.store.history_profiles(p.id)) == n_hist + 1                                        # one row


# ---------------------------------------------------------------- A4: --prune

# ---------------------------------------------------------------- A5: triage

def _save(lz, url, model, evidence, at):
    p = refine.build_profile(Target(kind="endpoint", location=url, model_hint=model, api_style="openai"),
                             [Evidence(field="identity.name", value=model, confidence=0.9,
                                       source="endpoint:response.model"), *evidence])
    p = refine.rebuild_at(p, at)
    lz.store.save(p)
    return p.id


# ---------------------------------------------------------------- A6, A7: direction_ablation

def _ablate(r, layers):
    def change(name, a):
        if not any(f"layers.{i}.mlp.down_proj.weight" in name for i in layers):
            return a
        w = a.astype(np.float64)
        return (w - np.outer(r, r @ w)).astype(np.float32)
    return change


def _copy(src, dst, change):
    dst.mkdir(parents=True)
    idx = tensorio.TensorIndex(src)
    tensorio.save(dst / "model.safetensors", {n: change(n, idx.array(n)) for n in idx.names()},
                  {n: idx.dtype(n) for n in idx.names()})
    for f in ("config.json", "tokenizer_config.json"):
        (dst / f).write_text((src / f).read_text())
    return dst


OLD_TENSOR_KEYS = {"shape", "dtype_a", "dtype_b", "layer", "changed", "changed_fraction", "nan_inf_a", "nan_inf_b",
                   "relative_change", "quant_grid", "changed_rows", "changed_cols", "structure", "energy_rank",
                   "energy_captured", "numeric_rank", "top_singular_values", "spectral_gap", "stable_rank",
                   "changed_col_indices", "rank_ratio"}


@pytest.mark.parametrize("dtype", ["F32", "BF16"])
def test_A6_one_direction_removed_from_output_writers_over_4_layers(tmp_path, dtype):
    d, _ = make_model(tmp_path / "a", dtype=dtype, hidden=64, inter=256, layers=4)
    r = np.random.default_rng(7).standard_normal(64)
    r /= np.linalg.norm(r)
    child = _copy(d, tmp_path / "b" / "m", _ablate(r, range(4)))
    res = forensics.diff(d, child)
    s = res["summary"]
    assert s["label"] == "direction_ablation", s
    assert s["direction_ablation"]["layers"] == [0, 1, 2, 3] and s["direction_ablation"]["writers"] == 4
    assert "removing one direction" in " ".join(s["reasons"])
    for t in res["tensors"].values():                       # M6: the kept vector never reaches the JSON
        assert set(t) <= OLD_TENSOR_KEYS
    json.dumps(res)


def test_A7_rank1_edits_with_different_directions_stay_low_rank(tmp_path):
    d, _ = make_model(tmp_path / "a", hidden=64, inter=256, layers=4)
    rng = np.random.default_rng(11)

    def change(name, a):
        if "mlp.down_proj.weight" not in name:
            return a
        u, v = rng.standard_normal(a.shape[0]), rng.standard_normal(a.shape[1])
        return (a + 0.05 * np.linalg.norm(a) * np.outer(u, v) / (np.linalg.norm(u) * np.linalg.norm(v))
                ).astype(np.float32)
    child = _copy(d, tmp_path / "b" / "m", change)
    s = forensics.diff(d, child)["summary"]
    assert s["label"] == "low_rank" and "direction_ablation" not in s


# ---------------------------------------------------------------- A8: per-host interval; old labels unchanged

def test_A8_host_interval_per_host_with_a_fake_clock_and_exp8_still_surgical(tmp_path):
    now = [0.0]
    waits = []

    def sleep(s):
        waits.append(round(s, 3))
        now[0] += s
    pacer = drift.HostPacer(1.0, clock=lambda: now[0], sleep=sleep)
    calls = []
    t = pacer.wrap(lambda method, url, headers, body: calls.append((now[0], url)) or (200, {}, {}))
    t("GET", "http://127.0.0.1:1/v1/models", {}, None)
    t("GET", "http://127.0.0.2:1/v1/models", {}, None)      # another host: not delayed
    now[0] += 0.25
    t("POST", "http://127.0.0.1:1/v1/chat/completions", {}, {})
    t("GET", "https://127.0.0.1:1/v1/models", {}, None)     # another scheme: another host key
    assert waits == [0.75]
    assert calls[2][0] - calls[0][0] >= 1.0 and calls[1][0] == 0.0
    from test_forensics import copy_model, exp8_edit
    d, _ = make_model(tmp_path / "a", hidden=64, inter=256, layers=8)
    child = copy_model(d, tmp_path / "b" / "m", change=exp8_edit)
    s = forensics.diff(d, child)["summary"]
    assert s["label"] == "surgical" and "direction_ablation" not in s
