# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cost 0.1.2 (core plan v0.23.0 §3 + revision m6): plan-only estimates, the structured result, read-only paths.
Prices here are fictional fixture values for `test-model` (never real prices)."""
from __future__ import annotations

import json
import os
import sqlite3

import yaml
from click.testing import CliRunner

import mll_cost
from mll_cost import core, ledger
from modellens import plugin_api
from modellens.detectors import endpoint as ep

URL = "http://127.0.0.1:1/v1"
FICTIONAL = {"input_per_mtok": 1.0, "output_per_mtok": 2.0}
KEYS = {"requests_min", "requests_max", "input_tokens", "output_tokens", "priced", "usd", "why_unpriced",
        "prices_as_of", "token_free", "notes", "listed", "max_cost"}


def _home():
    from pathlib import Path
    return Path(os.environ["MODELLENS_HOME"])


def _priced(budget=None):
    p = core.paths(create=True)
    p["prices"].write_text(yaml.safe_dump({"version": 1, "currency": "USD", "as_of": "2026-11-01", "source": "test",
                                           "prices": [{"host_class": "loopback", **FICTIONAL}]}))
    if budget is not None:
        p["config"].write_text(yaml.safe_dump({"version": 1, "monthly_budget_usd": budget, "warn_at_fraction": 0.01}))
    return p


def plan(stages, *, plan_only=True, options=None, part=(1, 1), listed=None, model="test-model", host="loopback"):
    return plugin_api.RequestPlan(command="probe", provider="openai", model=model, host_class=host,
                                  key_alias="key-x", stages=tuple(stages), options=options if options is not None else
                                  {"cost": {"max_cost": None}}, confirm=None, part=part, listed_price=listed,
                                  plan_only=plan_only)


ST = [plugin_api.PlannedStage("suite", 2, 3, ("hello",), 64)]


def test_dict_returned_and_lines_printed_without_a_tty(capsys):
    _priced()
    out = mll_cost.plugin.before_requests(plan(ST, listed={"prompt": 1, "completion": 2, "unit": "per Mtok",
                                                           "as_of": "2026-11-20"}))
    assert set(out) == KEYS
    assert out["requests_min"] == 2 and out["requests_max"] == 3 and out["priced"] is True
    assert out["usd"][0] <= out["usd"][1] and out["prices_as_of"] == "2026-11-01" and out["why_unpriced"] is None
    assert out["listed"] == [{"prompt": 1, "completion": 2, "unit": "per Mtok", "as_of": "2026-11-20"}]
    assert out["max_cost"] is None and out["token_free"] is False
    json.dumps(out)
    err = capsys.readouterr().err
    assert "cost: 2–3 requests" in err and "endpoint reports" in err


def test_unpriced_dict_and_parts():
    p1 = plan(ST, part=(1, 2), model="nope")
    assert mll_cost.plugin.before_requests(p1) is None
    out = mll_cost.plugin.before_requests(plan(ST, part=(2, 2), model="nope"))
    assert out["priced"] is False and out["usd"] is None and out["why_unpriced"]
    assert out["requests_min"] == 4


def test_rest_plan_only_returns_the_dict_but_prints_nothing(capsys):
    _priced()
    out = mll_cost.plugin.before_requests(plan(ST, options={}))
    assert out["priced"] is True and capsys.readouterr().err == ""


def test_max_cost_still_vetoes_in_plan_only():
    _priced()
    import pytest
    with pytest.raises(plugin_api.Veto):
        mll_cost.plugin.before_requests(plan(ST, options={"cost": {"max_cost": 1e-9}}))


def test_no_confirm_asked_in_plan_only():
    _priced()
    asked = []
    p = plugin_api.RequestPlan(command="probe", provider="openai", model="test-model", host_class="loopback",
                               key_alias="k", stages=tuple(ST), options={"cost": {}},
                               confirm=lambda q: asked.append(q) or False, plan_only=True)
    out = mll_cost.plugin.before_requests(p)
    assert asked == [] and out["priced"] is True


def test_before_creates_no_cost_folder():
    assert not (_home() / "cost").exists()
    mll_cost.plugin.before_requests(plan(ST))
    mll_cost.plugin.before_requests(plan(ST, plan_only=False, options={}))
    assert not (_home() / "cost").exists()


def test_ledger_untouched_by_a_plan_only_run_with_a_budget(tmp_path, monkeypatch):
    p = _priced(budget=0.01)
    ledger.append(p["ledger"], {"provider": "openai", "host_class": "loopback", "model": "test-model",
                                "input_tokens": 10, "output_tokens": 5})
    for suffix in ("-wal", "-shm"):
        (p["ledger"].parent / (p["ledger"].name + suffix)).unlink(missing_ok=True)
    before = (p["ledger"].read_bytes(), p["ledger"].stat().st_mtime_ns, sorted(os.listdir(p["dir"])))
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a) or (599, {}, {}))
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-plan-0123456789abcdefghij")
    from modellens import cli
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.sqlite"), "probe", URL, "--model", "test-model",
                                      "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert "cost" in doc["plugins_ran"] and set(doc["plugins"]["cost"]) == KEYS
    assert "budget" in r.stderr or "spent this month" in r.stderr
    assert calls == []
    assert (p["ledger"].read_bytes(), p["ledger"].stat().st_mtime_ns, sorted(os.listdir(p["dir"]))) == before


def test_rows_open_read_only(tmp_path):
    db = tmp_path / "l.sqlite"
    assert ledger.rows(db, "2026-11") == [] and not db.exists()
    con = sqlite3.connect(db)
    con.close()                                  # an empty file: no table yet
    assert ledger.rows(db, "2026-11") == []
    mode = db.stat().st_mode
    assert db.read_bytes() == b"" and db.stat().st_mode == mode


def test_doctor_is_read_only():
    out = mll_cost.plugin.doctor()
    assert out == {"cost folder": "not set up (run `mll cost init`)"}
    assert not (_home() / "cost").exists()
    _priced()
    out = mll_cost.plugin.doctor()
    assert "price table" in out and "ledger" in out


def test_cli_plan_only_text_shows_estimate(tmp_path, monkeypatch):
    _priced()
    monkeypatch.setattr(ep, "requests_transport", lambda *a: (599, {}, {}))
    from modellens import cli
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.sqlite"), "probe", URL, "--model", "test-model",
                                      "--plan-only"])
    assert r.exit_code == 0, r.output
    assert "cost: " in r.stderr and "plugins: " in r.stdout and "cost ran" in r.stdout
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.sqlite"), "probe", URL, "--model", "test-model",
                                      "--plan-only", "--json", "--max-cost", "0.000000001"])
    assert r.exit_code == 1 and json.loads(r.stdout)["refused"]["plugin"] == "cost"
