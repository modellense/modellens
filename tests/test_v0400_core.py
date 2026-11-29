# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.40.0 (plan v0.40.0 §4 and §7): refine only corrects. AT1 (CLI, no request, removed options, history count: m2),
AT2 (REST refine, the 422 body names fields and error kinds only: M1), AT3 (the probed model id in the watchlist),
AT4 (the re-measuring code is gone)."""
from __future__ import annotations

import importlib.util
import json
import re
import sqlite3
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, refine as refine_mod, service, watchlist as wl
from modellens.detectors import endpoint as ep
from modellens.refine import USER
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:9/v1"
MODEL = "gpt-4o-2024-08-06"
KEY = "sk-ant-api03-" + "Zq7Xw2Lp9Rt4Vb6Nm8Kc1Hd3Fg5Js0Ay" + "-" + "Ee1Uu2Ii3Oo4"


@pytest.fixture
def lz(tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lens
    lens.close()


def _ep(lz):
    p, _ = lz.probe(URL, MODEL, transport=FakeAPI(served=MODEL), guardrails=False)
    return p


def _row(db: Path, pid: str):
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT * FROM profiles WHERE id=?", (pid,)).fetchone()
    finally:
        con.close()


def _history(db: Path, pid: str) -> int:
    con = sqlite3.connect(db)
    try:
        return con.execute("SELECT count(*) FROM history WHERE profile_id=?", (pid,)).fetchone()[0]
    finally:
        con.close()


# ================================================================ AT1: refine on the command line

def test_at1_refine_cli_set_replace_unset_refusals_and_no_request(tmp_path, monkeypatch):
    db = tmp_path / "db.sqlite"
    lens = ModelLens(db, tmp_path / "out")
    p = _ep(lens)
    measured_vendor = p.get("identity.vendor")
    lens.close()
    api = FakeAPI(served=MODEL)
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)

    def run(*a):
        return CliRunner().invoke(cli.main, ["--db", str(db), "refine", p.id, *a])

    r = run("--set", "identity.vendor=X", "--json")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["correction"] == {"corrected": ["identity.vendor"], "removed": []}
    r = run("--set", "identity.vendor=Y")
    assert r.exit_code == 0, r.output
    lens = ModelLens(db, tmp_path / "out")
    q = lens.get(p.id)
    assert [e.value for e in q.evidence if e.source == USER and e.field == "identity.vendor"] == ["Y"]
    assert q.get("identity.vendor") == "Y"
    lens.close()
    r = run("--unset", "identity.vendor")
    assert r.exit_code == 0, r.output
    lens = ModelLens(db, tmp_path / "out")
    assert lens.get(p.id).get("identity.vendor") == measured_vendor
    lens.close()
    row, hist = _row(db, p.id), _history(db, p.id)
    for bad in (["--set", "security.x=1"], ["--set", "nofield"]):
        r = run(*bad)
        assert r.exit_code == 2, (bad, r.output)
        assert _row(db, p.id) == row and _history(db, p.id) == hist, bad
    r = run()                                                       # m2: nothing changed, nothing saved
    assert r.exit_code == 0 and "no change" in r.stdout, r.output
    assert _row(db, p.id) == row and _history(db, p.id) == hist
    for old in (["--guardrail-level", "1"], ["--guardrails"], ["--threshold", "0.5"], ["--auth-header", "bearer"],
                ["--route-pref", "none"], ["--plan-only"], ["-v"], ["-q"]):
        r = run(*old)
        assert r.exit_code == 2 and "No such option" in r.output, (old, r.output)
    assert api.log == []                                            # a counting transport: 0 requests


def test_at1_no_change_writes_no_history_row(lz, tmp_path):
    db = tmp_path / "db.sqlite"
    p = _ep(lz)
    lz.correct(p.id, {"identity.version": "3.1"})
    n = _history(db, p.id)
    row = _row(db, p.id)
    q, rep = lz.correct(p.id)
    assert rep == {"corrected": [], "removed": []} and _history(db, p.id) == n and _row(db, p.id) == row
    q, rep = lz.correct(p.id, {"identity.version": "3.1"})          # the same value again: no change either
    assert rep["corrected"] == ["identity.version"] and _history(db, p.id) == n and _row(db, p.id) == row
    assert q.get("identity.version") == "3.1"
    lz.correct(p.id, {"identity.version": "3.2"})
    assert _history(db, p.id) == n + 1


def test_at1_m1_help_says_any_dotted_field_name_is_accepted(tmp_path):
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "refine", "--help"])
    assert r.exit_code == 0
    text = " ".join(r.output.split())
    assert "Any dotted FIELD name is accepted" in text
    for gone in ("--guardrail-level", "--threshold", "--auth-header", "--route-pref", "--plan-only"):
        assert gone not in text


# ================================================================ AT2: REST refine

def test_at2_rest_refine_200_400_422_and_rounds_unchanged(lz):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    p = _ep(lz)
    rounds = p.refinement_rounds
    c = TestClient(create_app(lz))
    r = c.post(f"/models/{p.id}/refine", json={"corrections": {"identity.vendor": "X"}})
    assert r.status_code == 200 and r.json()["correction"]["corrected"] == ["identity.vendor"]
    assert r.json()["refinement_rounds"] == rounds
    before = lz.get(p.id).model_dump()
    r = c.post(f"/models/{p.id}/refine", json={"corrections": {"security.findings": []}})
    assert r.status_code == 400 and lz.get(p.id).model_dump() == before
    # work review m2: a name with leading/trailing whitespace is refused, never stored as a look-alike field
    for odd in ({"corrections": {" security.x": 1}}, {"corrections": {"identity.vendor ": "Y"}},
                {"corrections": {"\u00a0security.x": 1}}, {"unset": [" identity.vendor"]}):
        r = c.post(f"/models/{p.id}/refine", json=odd)
        assert r.status_code == 400, odd
        assert lz.get(p.id).model_dump() == before
        assert not any(f != f.strip() for f in lz.get(p.id).fields)
    for old in ({"guardrail_level": 1}, {"plan_only": True}):
        r = c.post(f"/models/{p.id}/refine", json=old)
        assert r.status_code == 422, old
        assert next(iter(old)) in r.json()["error"]


def test_at2_m1_422_never_echoes_input_values(lz):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    p = _ep(lz)
    c = TestClient(create_app(lz))
    cases = [(f"/models/{p.id}/refine", {"api_key": KEY}),
             (f"/models/{p.id}/refine", {"corrections": KEY}),
             ("/probe", {"base_url": URL, "guardrail_level": KEY}),
             ("/probe", {"api_key": KEY})]
    for path, body in cases:
        r = c.post(path, json=body)
        assert r.status_code == 422, (path, r.text)
        text = r.text
        assert all(KEY[i:i + 8] not in text for i in range(len(KEY) - 7)), (path, text)
        err = r.json()["error"]
        assert re.search(r"\b(api_key|corrections|guardrail_level|base_url)\b", err), err
    r = c.post(f"/models/{p.id}/refine", json={"api_key": KEY})
    assert "api_key" in r.json()["error"] and "extra" in r.json()["error"]
    r = c.post(f"/models/{p.id}/refine", content=b"{not json " + KEY.encode(), headers={"content-type": "application/json"})
    assert r.status_code == 422 and KEY[:8] not in r.text


# ================================================================ AT3: the probed model id in the watchlist

def _stub(mode):
    from starlette.testclient import TestClient
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    ts = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = ts
    spec.loader.exec_module(ts)
    c = TestClient(ts.make_stub_app(mode=mode))

    def transport(method, url, headers, body):
        r = c.request(method, url.split("http://testserver", 1)[-1], json=body)
        try:
            data = r.json()
        except ValueError:
            data = r.text
        return r.status_code, dict(r.headers), data
    return transport


def test_at3_keyless_probe_of_an_abliterated_model_id_is_a_watchlist_row(lz):
    model = "huihui-ai/Llama-3.2-3B-Instruct-abliterated"
    p, _ = lz.probe("http://testserver/api/v1", model, no_key=True, transport=_stub("listing-openrouter"))
    p = lz.get(p.id)
    assert "identity.name" not in p.fields
    rules, _ = wl.load()
    out, _ = wl.rows([lz.store.get(p.id)], rules)
    [row] = out
    assert [i["source"] for i in row["items"]] == [wl.TARGET_SOURCE] == ["target:model"]


# ================================================================ AT4: the re-measuring code is gone

def test_at4_no_module_references_them():
    pat = re.compile(r"\brefine_stages\b|\bresolve_refine_level\b|\blens\.refine\(|\blz\.refine\(|"
                     r"\bModelLens\.refine\b|\brefine\.refine\b|from \.refine import [^\n]*\brefine\b(?!_)")
    roots = [ROOT / "modellens", *sorted((ROOT / "plugins").glob("*/mll_*"))]
    hits = [f"{f.relative_to(ROOT)}:{i}" for r in roots for f in sorted(r.rglob("*.py"))
            for i, line in enumerate(f.read_text().splitlines(), 1) if pat.search(line)]
    assert hits == []
