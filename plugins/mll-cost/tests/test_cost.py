# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.0 acceptance tests (§mll-cost +).
Prices in these tests are fictional fixture values for a model called `test-model` (never real prices)."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import click
import pytest
import yaml
from click.testing import CliRunner

import mll_cost
from mll_cost import core, estimate as est, ledger, prices
from modellens import plugin_api, plugins
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[3]
URL = "http://127.0.0.1:1/v1"
PUBLIC = "https://api.example.org/v1"
FICTIONAL = {"input_per_mtok": 1.0, "output_per_mtok": 2.0}


def write_prices(entries, as_of="2026-11-21"):
    p = core.paths()["prices"]
    p.write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": as_of, "source": "test fixture",
                                 "prices": entries}))
    return p


def cli():
    from modellens import cli as c
    return c


def run(args, api=None, monkeypatch=None, tmp_path=None):
    if api is not None:
        monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli().main, ["--db", str(tmp_path / "db.sqlite"), *args])


def plan(stages, provider="openai", model="test-model", host="public", command="probe", options=None, confirm=None):
    return plugin_api.RequestPlan(command=command, provider=provider, model=model, host_class=host, key_alias="key-x",
                                  stages=tuple(stages), options=options or {}, confirm=confirm)


# ---------------------------------------------------------------- 1: packaging

def test_1_loaded_with_api_2_and_imports_only_plugin_api():
    assert mll_cost.plugin.api == 2 and mll_cost.plugin.api in plugin_api.SUPPORTED_APIS
    assert "cost" in [p.name for p in plugins.active()]
    bad = []
    for f in (Path(mll_cost.__file__).parent).rglob("*.py"):
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("modellens"):
                if n.module != "modellens.plugin_api":
                    bad.append(f"{f.name}: {n.module}")
            if isinstance(n, ast.Import):
                bad += [f"{f.name}: {a.name}" for a in n.names if a.name.startswith("modellens")]
    assert not bad, bad


def test_1_licence_files():
    pkg = Path(mll_cost.__file__).parents[1]
    assert "Apache License" in (pkg / "LICENSE").read_text() and "Copyright 2026 Filip Palian" in (pkg / "NOTICE").read_text()
    assert "LLM/AI assistance" in (pkg / "README.md").read_text()


# ---------------------------------------------------------------- 2, 3: templates and validation

def test_2_init_writes_templates_without_prices_and_never_overwrites(tmp_path, monkeypatch):
    r = run(["cost", "init"], tmp_path=tmp_path)
    assert r.exit_code == 0, r.output
    p = core.paths()
    assert (p["prices"].stat().st_mode & 0o777) == 0o600
    doc = yaml.safe_load(p["prices"].read_text())
    assert doc["prices"] == [] and doc["as_of"] is None
    assert not any(c.isdigit() for line in p["prices"].read_text().splitlines()
                   if "per_mtok" in line and not line.strip().startswith("#") for c in line)
    p["prices"].write_text("mine")
    run(["cost", "init"], tmp_path=tmp_path)
    assert p["prices"].read_text() == "mine"


@pytest.mark.parametrize("entries", [
    [{"provider": "openai", "model": "m", "input_per_mtok": -1, "output_per_mtok": 1}],
    [{"provider": "openai", "model": "m", "input_per_mtok": "1", "output_per_mtok": 1}],
    [{"provider": "openai", "model": "m", "input_per_mtok": float("nan"), "output_per_mtok": 1}],
    [{"provider": "openai", "model": "m", "input_per_mtok": float("inf"), "output_per_mtok": 1}],
    [{"provider": "openai", "model": "m", "input_per_mtok": 1, "output_per_mtok": 1, "colour": "red"}],
    [{"provider": "openai", "model": "m", "input_per_mtok": 1, "output_per_mtok": 1}] * 2,
    [{"provider": "grpc", "model": "m", "input_per_mtok": 1, "output_per_mtok": 1}],
    [{"host_class": "moon", "input_per_mtok": 1, "output_per_mtok": 1}],
    [{"provider": "openai", "model": "m", "host_class": "loopback", "input_per_mtok": 1, "output_per_mtok": 1}],
    [{"provider": "openai", "model": "m", "input_per_mtok": 1}],
])
def test_3_bad_tables_are_refused(entries):
    with pytest.raises(prices.TableError):
        prices.validate({"version": 1, "prices": entries})


def test_3_bad_date_aliases_size_symlink(tmp_path):
    with pytest.raises(prices.TableError):
        prices.validate({"version": 1, "as_of": "last week", "prices": []})
    p = core.paths()["prices"]
    p.write_text("version: 1\nprices: &a []\nsource: *a\n")
    with pytest.raises(prices.TableError, match="aliases"):
        prices.load(p)
    p.write_text("version: 1\nprices: []\n#" + "x" * 70000)
    with pytest.raises(prices.TableError, match="KB"):
        prices.load(p)
    p.unlink()
    target = tmp_path / "elsewhere.yaml"
    target.write_text("version: 1\nprices: []\n")
    p.symlink_to(target)
    with pytest.raises(prices.TableError, match="symlink"):
        prices.load(p)


def test_3_lookup_precedence_and_ambiguity():
    t = prices.validate({"version": 1, "prices": [
        {"provider": "openai", "model": "test-*", "input_per_mtok": 5, "output_per_mtok": 5},
        {"provider": "openai", "model": "test-model", **FICTIONAL},
        {"provider": "openai", "model": "x-?", "input_per_mtok": 1, "output_per_mtok": 1},
        {"provider": "openai", "model": "x*a", "input_per_mtok": 2, "output_per_mtok": 2},
        {"host_class": "loopback", "input_per_mtok": 0, "output_per_mtok": 0}]})
    assert prices.lookup(t, "openai", "test-model", "public")[0] == FICTIONAL           # exact wins
    assert prices.lookup(t, "openai", "test-other", "public")[0]["input_per_mtok"] == 5
    assert prices.lookup(t, "openai", "TEST-model", "public")[0] is None                # case-sensitive
    assert prices.lookup(t, "openai", "x-a", "public")[0] is None                       # equal-length globs
    assert prices.lookup(t, "openai", "anything", "loopback")[0]["input_per_mtok"] == 0
    assert prices.lookup(t, "anthropic", "test-model", "public")[0] is None
    assert prices.lookup(t, "openai", None, "public")[1].startswith("model unknown")


# ---------------------------------------------------------------- 4, B2, R1, R4: estimates

def test_4_probe_plan_bounds_follow_the_core_stages():
    st = ep.probe_stages(True, "openai")
    e = est.bounds(plan(st))
    assert e.requests_lo == sum(s.requests_min for s in st)
    assert e.requests_hi == sum(s.requests_max for s in st)     # the core's maxima already hold the retries
    assert e.in_lo < e.in_hi and e.out_lo < e.out_hi


def test_R1_anthropic_want_text_includes_thinking_headroom():
    st = [plugin_api.PlannedStage("guardrails", 9, 9, ("x",), 250)]
    o = est.bounds(plan(st, provider="openai")).out_hi
    a = est.bounds(plan(st, provider="anthropic")).out_hi
    assert a - o >= 9 * ep.THINKING_HEADROOM


def test_m1_a_sampled_stage_is_not_multiplied_twice():
    st = [plugin_api.PlannedStage("sample", 8, 802, ("p",), 8, 100)]
    e = est.bounds(plan(st, command="probe"))
    assert e.out_hi == 802 * 8


def test_4_listing_stage_has_no_tokens_and_evaluate_note():
    e = est.bounds(plan([plugin_api.PlannedStage("models", 1, None)], command="evaluate"))
    assert e.in_hi == e.out_hi == 0 and e.requests_hi is None and "system prompt not counted" in e.notes


# ---------------------------------------------------------------- 5, B1: --max-cost

def test_5_cap_below_refuses_with_zero_requests(tmp_path, monkeypatch):
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    api = FakeAPI(served="test-model")
    r = run(["probe", URL.replace("127.0.0.1", "localhost"), "--model", "test-model", "--max-cost", "0.000001"],
            api, monkeypatch, tmp_path)
    assert r.exit_code == 1 and "refused by plugin cost" in r.output, r.output
    assert api.log == []


def test_5_cap_above_runs_and_no_price_refuses(tmp_path, monkeypatch):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    api = FakeAPI()
    r = run(["probe", URL, "--model", "m", "--no-guardrails", "--max-cost", "5"], api, monkeypatch, tmp_path)
    assert r.exit_code == 0, r.output
    write_prices([])
    api2 = FakeAPI()
    r2 = run(["probe", URL, "--model", "m", "--max-cost", "5"], api2, monkeypatch, tmp_path)
    assert r2.exit_code == 1 and "cannot check --max-cost" in r2.output and api2.log == []   # R2: loopback unpriced


@pytest.mark.parametrize("value", ["nan", "inf", "0", "-1"])
def test_B1_bad_cap_values(tmp_path, monkeypatch, value):
    api = FakeAPI()
    r = run(["probe", URL, "--model", "m", "--max-cost", value], api, monkeypatch, tmp_path)
    assert r.exit_code == 2 and api.log == []


def test_B1_cap_refused_when_the_plugin_is_not_ready(tmp_path, monkeypatch):
    monkeypatch.delenv("MODELLENS_PLUGINS_STRICT", raising=False)     # a refused setup, as users see it
    monkeypatch.setattr(mll_cost.CostPlugin, "setup", lambda self, lens: (_ for _ in ()).throw(RuntimeError("x")))
    mll_cost.plugin.ready = False
    api = FakeAPI()
    r = run(["probe", URL, "--model", "m", "--max-cost", "5"], api, monkeypatch, tmp_path)
    assert r.exit_code == 2 and "cannot be checked" in r.output and api.log == []


@pytest.mark.parametrize("cmd", [["probe", "--help"],      # refine sends nothing (2026-11-29)
                                 ["evaluate", "--help"], ["drift", "--help"]])
def test_5_option_on_every_request_command(tmp_path, cmd):
    assert "--max-cost" in run(cmd, tmp_path=tmp_path).output


# ---------------------------------------------------------------- 6, M6, m7: shell confirmation

def _before(p):
    core.before(mll_cost.plugin, p)


def test_6_confirm_above_threshold_and_refusal(tmp_path):
    write_prices([{"provider": "openai", "model": "test-model", "input_per_mtok": 1000, "output_per_mtok": 1000}])
    st = ep.probe_stages(False, "openai")
    asked = []
    with pytest.raises(plugin_api.Veto, match="not confirmed"):
        _before(plan(st, confirm=lambda q: asked.append(q) or False))
    assert asked
    _before(plan(st, confirm=lambda q: True))
    write_prices([{"provider": "openai", "model": "test-model", "input_per_mtok": 0.0, "output_per_mtok": 0.0}])
    _before(plan(st, confirm=lambda q: pytest.fail("asked below the threshold")))


@pytest.mark.parametrize("exc", [click.Abort, EOFError, KeyboardInterrupt])
def test_m7_ctrl_c_at_the_question_is_not_confirmed(exc):
    def boom(q):
        raise exc()
    with pytest.raises(plugin_api.Veto, match="not confirmed"):
        _before(plan([plugin_api.PlannedStage("fingerprint", 8, 802, ("p",), 8, 100)], confirm=boom))


def test_M6_R3_no_price_asks_for_large_public_runs_only():
    small = ep.probe_stages(True, "openai")                       # default probe: max 30
    _before(plan(small, confirm=lambda q: pytest.fail("a default probe is not asked")))
    big = [plugin_api.PlannedStage("fingerprint", 8, 802, ("p",), 8, 100)]
    with pytest.raises(plugin_api.Veto):
        _before(plan(big, confirm=lambda q: False))
    _before(plan(big, host="loopback", confirm=lambda q: pytest.fail("local runs are not asked")))
    _before(plan(big))                                                  # no confirm (shell -r, scripts)


# ---------------------------------------------------------------- 7, M5, n4: ledger

def test_7_one_row_per_request_and_privacy(tmp_path, monkeypatch):
    key = "sk-ledger-0123456789abcdef"
    monkeypatch.setenv("MODELLENS_API_KEY", key)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    api = FakeAPI()
    with pytest.raises(ep.CredentialURLError):       # core 0.43.3: a key in the query is refused before any plan
        lz.probe(f"http://127.0.0.1:1/v1?api-key={key}", "m", transport=api, guardrails=False)
    assert api.log == [] and not core.paths()["ledger"].exists()
    lz.probe("http://127.0.0.1:1/v1", "m", transport=api, guardrails=False)
    rows = ledger.rows(core.paths()["ledger"], ledger.this_month())
    assert len(rows) == len(api.log)
    assert all(r["command"] == "probe" and r["host_class"] == "loopback" for r in rows)
    data = core.paths()["ledger"].read_bytes()
    probe_text = ep.load_probes()["identity"][0]["prompt"].encode()
    assert key.encode() not in data and b"api-key" not in data and probe_text not in data
    assert (core.paths()["ledger"].stat().st_mode & 0o777) == 0o600


def test_n4_evaluate_prompts_never_stored(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    p, _ = lz.probe(URL, "m", transport=FakeAPI(), guardrails=False)
    lz.evaluate(p.id, "arith-smoke", transport=FakeAPI(), limit=2)
    from modellens.evals import suites
    q = suites.load("arith-smoke").items[0].prompt.encode()
    assert q not in core.paths()["ledger"].read_bytes()


WRITER = """
from mll_cost import core as c, ledger as led
for i in range(200):
    led.append(c.paths()["ledger"], {"provider": "openai", "command": "t", "method": "POST", "status": 200,
                                     "outcome": "ok", "input_tokens": 1, "output_tokens": 1})
"""


def test_M5_two_processes_lose_nothing(tmp_path):
    import subprocess
    import sys
    env = {**os.environ}
    ps = [subprocess.Popen([sys.executable, "-c", WRITER], env=env) for _ in range(2)]
    assert [p.wait(120) for p in ps] == [0, 0]
    assert len(ledger.rows(core.paths()["ledger"], ledger.this_month())) == 400


def test_7_ledger_failure_warns_once_and_run_completes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ledger, "append", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    p, _ = lz.probe(URL, "m", transport=FakeAPI(), guardrails=False)
    assert p.get("identity.name") and capsys.readouterr().err.count("plugin cost failed in after_request") == 1


# ---------------------------------------------------------------- 8, m2, m4, m8: mll cost

def test_8_month_summary_with_fictional_prices(tmp_path, monkeypatch):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    lz.probe(URL, "m", transport=FakeAPI(), guardrails=False)
    r = run(["cost", "--json"], tmp_path=tmp_path)
    s = json.loads(r.output)
    (g,) = s["groups"]
    assert s["timezone"] == "UTC" and g["requests"] > 0 and g["cost_usd"] > 0 and g["unpriced"] == 0
    exp = (g["input_tokens"] * 1.0 + g["output_tokens"] * 2.0) / 1e6
    assert g["cost_usd"] == pytest.approx(exp)
    assert run(["cost", "--month", "2026-13"], tmp_path=tmp_path).exit_code == 2


def test_m2_cache_semantics_per_api_style():
    pr = {"input_per_mtok": 1.0, "output_per_mtok": 0.0, "cache_read_per_mtok": 0.1}
    assert prices.cost(pr, "openai", 100, 0, cache_read=40) == pytest.approx((60 + 4) / 1e6)
    assert prices.cost(pr, "anthropic", 100, 0, cache_read=40) == pytest.approx((100 + 4) / 1e6)


def test_8_budget_warning(tmp_path, monkeypatch):
    write_prices([{"host_class": "loopback", "input_per_mtok": 1e6, "output_per_mtok": 1e6}])
    core.paths()["config"].write_text("version: 1\nmonthly_budget_usd: 1\nwarn_at_fraction: 0.5\n")
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    lz.probe(URL, "m", transport=FakeAPI(), guardrails=False)
    assert "past 50% of the monthly budget" in run(["cost"], tmp_path=tmp_path).output


@pytest.mark.parametrize("text", ["version: 1\nconfirm_above_requests: -1\n", "version: 1\nwarn_at_fraction: 2\n",
                                  "version: 1\nmystery: 1\n", "version: 1\nmonthly_budget_usd: .nan\n"])
def test_m4_bad_config(text):
    core.paths()["config"].write_text(text)
    with pytest.raises(prices.TableError):
        prices.load_config(core.paths()["config"])


# ---------------------------------------------------------------- 9, m5: pipes unchanged

def test_9_pipes_see_nothing_new(tmp_path, monkeypatch):
    write_prices([{"host_class": "loopback", "input_per_mtok": 1e6, "output_per_mtok": 1e6}])
    core.paths()["config"].write_text("version: 1\nmonthly_budget_usd: 0.000001\n")
    r = run(["probe", URL, "--model", "m", "--no-guardrails"], FakeAPI(), monkeypatch, tmp_path)
    assert r.exit_code == 0 and "cost:" not in r.output and "cost:" not in (r.stderr or "")


def test_m5_rest_prints_nothing(tmp_path, capsys):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    import modellens.detectors.endpoint as epm
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    epm_transport = epm.requests_transport
    epm.requests_transport = FakeAPI()
    try:
        TestClient(create_app(lz)).post("/probe", json={"base_url": URL, "model": "m", "guardrails": False})
    finally:
        epm.requests_transport = epm_transport
    assert "cost:" not in capsys.readouterr().err


# ---------------------------------------------------------------- M3: estimate errors

def test_M3_estimate_error_refuses_only_with_a_cap(monkeypatch):
    monkeypatch.setattr(est, "bounds", lambda p: (_ for _ in ()).throw(ValueError("odd plan")))
    _before(plan([]))                                                    # no cap, no question: runs
    with pytest.raises(plugin_api.Veto, match="estimate failed"):
        _before(plan([], options={"cost": {"max_cost": 1.0}}))


# ---------------------------------------------------------------- B3, 10: nothing under the real home

# ---------------------------------------------------------------- work-review fixes F1-F11 (v0.18.0)

def test_F1_grouped_plans_are_decided_on_their_total():
    # each part alone stays under the cap (about $0.0075); only their total breaks it
    write_prices([{"provider": "openai", "model": "cheap", "input_per_mtok": 10.0, "output_per_mtok": 10.0},
                  {"provider": "openai", "model": "dear", "input_per_mtok": 10.0, "output_per_mtok": 10.0}])
    st = [plugin_api.PlannedStage("suite", 5, 8, ("2+2",), 64)]
    alone = plugin_api.RequestPlan("compare", "openai", "dear", "public", "k", tuple(st), {"cost": {"max_cost": 0.01}})
    _before(alone)
    opts = {"cost": {"max_cost": 0.01}}
    p1 = plugin_api.RequestPlan("compare", "openai", "cheap", "loopback", "k", tuple(st), opts, None, (1, 2))
    p2 = plugin_api.RequestPlan("compare", "openai", "dear", "public", "k", tuple(st), opts, None, (2, 2))
    _before(p1)                                     # part 1 alone decides nothing
    with pytest.raises(plugin_api.Veto, match="above --max-cost"):
        _before(p2)


def test_F1_rows_attributed_to_their_own_target(tmp_path):
    st = [plugin_api.PlannedStage("suite", 1, 1, ("x",), 1)]
    p1 = plugin_api.RequestPlan("compare", "openai", "cheap", "loopback", "k", tuple(st), {}, None, (1, 2))
    p2 = plugin_api.RequestPlan("compare", "openai", "dear", "public", "k", tuple(st), {}, None, (2, 2))
    _before(p1)
    _before(p2)
    for model in ("cheap", "dear"):
        core.after(mll_cost.plugin, plugin_api.RequestRecord("compare", "openai", model, "k", "POST", "/chat", 200, "ok",
                                                            5, 1))
    rows = ledger.rows(core.paths()["ledger"], ledger.this_month())
    assert {(r["model"], r["host_class"]) for r in rows} == {("cheap", "loopback"), ("dear", "public")}


def test_F2_broken_ledger_never_blocks_without_a_cap(tmp_path):
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    core.paths()["config"].write_text("version: 1\nmonthly_budget_usd: 10\n")
    core.paths()["ledger"].write_bytes(b"not a database at all" * 100)
    _before(plan(ep.probe_stages(False, "openai")))          # runs (no cap, no question)


def test_F5_anthropic_listing_does_not_make_every_run_ask():
    small = ep.probe_stages(True, "anthropic")
    _before(plan(small, provider="anthropic", confirm=lambda q: pytest.fail("a default Claude probe is not asked")))


def test_F6_messages_are_escaped():
    write_prices([])
    with pytest.raises(plugin_api.Veto) as ei:
        _before(plan([plugin_api.PlannedStage("x", 1, 1, ("p",), 1)], model="m\x1b[31m", options={"cost": {"max_cost": 1}}))
    assert "\x1b" not in str(ei.value)


@pytest.mark.parametrize("text", ["version: 1\nas_of: 2026-02-30\nprices: []\n",
                                  "version: 1\nprices: [{provider: openai, model: m, input_per_mtok: "
                                  + "9" * 400 + ", output_per_mtok: 1}]\n",
                                  "version: 1\nprices: " + "[" * 2000 + "]" * 2000 + "\n"])
def test_F7_odd_tables_are_table_errors_and_cli_says_one_line(text, tmp_path):
    core.paths()["prices"].write_text(text)
    with pytest.raises(prices.TableError):
        prices.load(core.paths()["prices"])
    for cmd in (["cost"], ["cost", "prices"]):
        r = run(cmd, tmp_path=tmp_path)
        assert "Traceback" not in r.output and not isinstance(r.exception, (ValueError, RecursionError, OverflowError))


def test_F8_summary_keeps_host_class_apart(tmp_path):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    for model, host in (("a", "loopback"), ("a", "public")):
        core.CURRENT.set(None)
        ledger.append(core.paths()["ledger"], {"provider": "openai", "host_class": host, "key_alias": "k", "model": model,
                                               "command": "probe", "input_tokens": 10, "output_tokens": 1})
    s = core.summary(ledger.this_month())
    assert sorted(g["host_class"] for g in s["groups"]) == ["loopback", "public"]


def test_F9_term_dumb_hides_the_line(tmp_path, monkeypatch, capsys):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    monkeypatch.setattr(core.sys.stderr, "isatty", lambda: True, raising=False)
    monkeypatch.setenv("TERM", "dumb")
    _before(plan(ep.probe_stages(False, "openai"), host="loopback", options={"cost": {"max_cost": None}}))
    assert "cost:" not in capsys.readouterr().err


def test_F9_rest_on_a_terminal_prints_nothing(tmp_path, monkeypatch, capsys):
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    monkeypatch.setattr(core.sys.stderr, "isatty", lambda: True, raising=False)
    monkeypatch.setenv("TERM", "xterm")
    _before(plan(ep.probe_stages(False, "openai"), host="loopback", options={}))     # REST: no plugin options
    assert "cost:" not in capsys.readouterr().err
    _before(plan(ep.probe_stages(False, "openai"), host="loopback", options={"cost": {"max_cost": None}}))
    assert "cost:" in capsys.readouterr().err                                               # the CLI on a terminal


def test_F9_symlinked_ledger_refused(tmp_path):
    target = tmp_path / "elsewhere.sqlite"
    target.write_bytes(b"")
    core.paths()["ledger"].symlink_to(target)
    with pytest.raises(OSError, match="symlink"):
        ledger.append(core.paths()["ledger"], {"provider": "openai"})


def test_F9_retries_stay_inside_the_estimate(tmp_path, monkeypatch):
    """A temperature rejection (one retry) and the thinking retries are inside the high bound."""
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    api = FakeAPI()
    inner = api.__call__

    def rejecting(method, url, headers, body):
        if body and "temperature" in body:
            api.log.append((method, url, body))
            return 400, {}, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model."}}
        return inner(method, url, headers, body)
    r = run(["probe", URL, "--model", "m", "--max-cost", "1000"], rejecting, monkeypatch, tmp_path)
    assert r.exit_code == 0
    import re as _re
    m = _re.search(r"cost: (\d+)(?:–(\d+))? requests?", r.stderr)      # core 0.43.4 (B5): equal ends print once
    assert m and int(m.group(1)) <= len(api.log) <= int(m.group(2) or m.group(1))


def test_F10_existing_wide_modes_are_tightened(tmp_path):
    d = core.paths()["dir"]
    os.chmod(d, 0o755)
    core.paths()
    assert (d.stat().st_mode & 0o777) == 0o700


def test_F11_compare_system_note():
    e = est.bounds(plan([plugin_api.PlannedStage("suite", 1, 1, ("x",), 1)], command="compare"))
    assert "system prompt not counted" in e.notes


# ---------------------------------------------------------------- 0.1.1 (core 0.21.0 train): keyless runs, listed prices

def test_011_m6_a_keyless_plan_costs_nothing_and_a_cap_never_refuses_it(tmp_path, monkeypatch, capsys):
    p = plan([plugin_api.PlannedStage("keyless", 1, 1)], host="public", options={"cost": {"max_cost": 0.01}})
    _before(p)                                                # no price on file: still priced at $0
    assert "$0.0000" in capsys.readouterr().err
    api = FakeAPI()
    r = run(["probe", PUBLIC, "--no-key", "--max-cost", "0.01"], api, monkeypatch, tmp_path)
    assert r.exit_code == 0, r.output
    # core 0.56.0: a /v1 base also sends the three keyless root GETs (/version, /api/version,
    # /api/ps); still GETs only, still priced at $0 and never refused by the cap.
    assert len(api.log) == 4 and all(entry[0] == "GET" for entry in api.log)


def test_011_a_token_stage_without_a_price_still_refuses():
    p = plan([plugin_api.PlannedStage("keyless", 1, 1), plugin_api.PlannedStage("sampling check", 1, 2, ("x",), 1)],
             options={"cost": {"max_cost": 5.0}})
    with pytest.raises(plugin_api.Veto, match="cannot check --max-cost"):
        _before(p)


def test_011_listed_price_is_shown_never_used(tmp_path, capsys):
    write_prices([{"provider": "openai", "model": "test-model", **FICTIONAL}])
    lp = {"prompt": "0.000001", "completion": "0.000002\x1b[31m", "unit": "USD per token", "as_of": "2026-11-20"}
    st = [plugin_api.PlannedStage("sampling check", 1, 2, ("x",), 1)]
    with_lp = plugin_api.RequestPlan(command="probe", provider="openai", model="test-model", host_class="public",
                                     key_alias="k", stages=tuple(st), options={"cost": {"max_cost": 5.0}},
                                     listed_price=lp)
    _before(with_lp)
    err = capsys.readouterr().err
    line = next(x for x in err.splitlines() if x.startswith("cost: endpoint reports"))
    assert line == ("cost: endpoint reports: prompt 0.000001, completion 0.000002\\x1b[31m USD per token "
                    "(listing, 2026-11-20 UTC)")
    _before(plan(st, options={"cost": {"max_cost": 5.0}}))
    base = capsys.readouterr().err
    assert [x for x in err.splitlines() if not x.startswith("cost: endpoint")] == base.splitlines()   # range unchanged
    with pytest.raises(plugin_api.Veto):                      # never used for the cap
        _before(plugin_api.RequestPlan(command="probe", provider="openai", model="nope", host_class="public",
                                       key_alias="k", stages=tuple(st), options={"cost": {"max_cost": 5.0}},
                                       listed_price=lp))


def test_011_the_core_fills_listed_price_from_the_stored_profile(tmp_path, monkeypatch):
    from modellens.schemas import Evidence
    seen = []
    monkeypatch.setattr(core, "before", lambda plugin, p: seen.append(p))
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "o")
    api = FakeAPI(served="test-model")
    p, _ = lz.probe(URL, "test-model", transport=api, guardrails=False)
    assert seen[-1].listed_price is None
    p.evidence.append(Evidence(field="deployment.listed_price", value={"prompt": "1", "completion": "2",
                                                                       "unit": "not stated"},
                               confidence=0.6, source="listing:sambanova"))
    from modellens.refine import rebuild
    day = lz.store.save(rebuild(p)).updated_at[:10]
    lz.drift(p.id, transport=api)         # 0.40.0: refine sends nothing; drift plans from the profile
    assert seen[-1].command == "drift" and seen[-1].listed_price == {"prompt": "1", "completion": "2", "unit": "not stated", "as_of": day}
    lz.close()


# ---------------------------------------------------------------- core 0.36.0: `mll chat`
def test_chat_cap_below_the_worst_case_refused_with_zero_requests(tmp_path, monkeypatch):
    """The plan's stage carries the --max-input-bytes ceiling, so a short first text cannot slip under the cap."""
    write_prices([{"host_class": "loopback", **FICTIONAL}])
    api = FakeAPI()
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, _ = lens.probe(URL, "m", "openai", guardrails=False, transport=api)
    lens.close()
    api.log.clear()
    args = ["chat", p.id, "-m", "hi", "--no-log", "--max-requests", "1", "--max-tokens", "1"]
    r = run([*args, "--max-cost", "0.001"], api, monkeypatch, tmp_path)
    assert r.exit_code == 1 and "refused by plugin cost" in r.output, r.output
    assert api.log == []
    r = run([*args, "--max-cost", "1"], api, monkeypatch, tmp_path)
    assert r.exit_code == 0, r.output
    assert "--max-cost" in run(["chat", "--help"], tmp_path=tmp_path).output
