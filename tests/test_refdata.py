# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.31.0: own reference data and the price check (plan v0.31.0, acceptance A1-A9 and the revisions M1-M8, m).

Offline: models.dev replies come from `scripts/test_server.py`'s REFDATA_MODES (a trimmed copy of the owner-approved
record tests/fixtures/fld/records/modelsdev-2026-11-26, in process or over a socket on 127.0.0.1). Every test has its own
MODELLENS_HOME; the shipped snapshot is opted into explicitly (tests/conftest.py turns it off for every other test).
"""
from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from click.testing import CliRunner

import stub_harness as rc
from modellens import cli, hooks, plugins, refine, triage
from modellens.detectors import endpoint as ep
from modellens.refdata import match as rm
from modellens.refdata import snapshot as rsnap
from modellens.refdata import sources as rsrc
from modellens.refdata import store as rs
from modellens.refdata import validate as rv
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[1]
TS = rc.test_server()
SNAPSHOT = ROOT / "modellens" / "refdata" / "snapshot.json"
RECORD = ROOT / "tests" / "fixtures" / "fld" / "records" / "modelsdev-2026-11-26"
URL = "http://127.0.0.1:9/api.json"
BASE = "http://127.0.0.1:9/v1"
FORBIDDEN = re.compile(r"rogue|stolen|fraud|hidden|malicious", re.I)


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    monkeypatch.setenv("MODELLENS_REFDATA_MODELSDEV_URL", URL)
    rs._CACHE.clear()
    yield tmp_path / "home"
    rs._CACHE.clear()


@pytest.fixture
def shipped(monkeypatch, home):
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", str(SNAPSHOT))
    rs._CACHE.clear()
    return home


@pytest.fixture
def lens(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lz
    lz.close()


def ref_transport(mode=None, log=None, body=None):
    """A transport for the refdata client: the stub app of `mode` in process (max_bytes honoured), or a fixed body."""
    from starlette.testclient import TestClient
    c = TestClient(TS.make_stub_app(mode=mode, max_requests=2000)) if body is None else None

    def transport(method, url, headers, req_body, max_bytes=ep.MAX_LISTING_BYTES):
        if log is not None:
            log.append((method, url, dict(headers), max_bytes))
        if body is not None:
            raw = json.dumps(body).encode()
            raw, cut = raw[:max_bytes], len(raw) > max_bytes
            return 200, {}, ep.parse_body(raw, cut)
        r = c.request(method, urlsplit(url).path, json=req_body, headers=headers)
        raw, cut = ep.read_capped(iter([r.content[i:i + 65536] for i in range(0, len(r.content), 65536)]), max_bytes)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)
    return transport


def run(lz, *args, **kw):
    return CliRunner().invoke(cli.main, list(args), obj=lz, catch_exceptions=False, **kw)


def listed(prompt: str, completion: str, unit: str = "USD per token") -> Evidence:
    return Evidence(field="deployment.listed_price", value={"prompt": prompt, "completion": completion, "unit": unit},
                    confidence=0.6, source="listing:openrouter", note="listed by the endpoint (self-reported)")


def endpoint_profile(lz, served: str, price: Evidence | None = None, base: str = BASE):
    ev = [Evidence(field="identity.name", value=served, confidence=0.9, source="endpoint:response.model")]
    if price is not None:
        ev.append(price)
    return lz._upsert(Target(kind="endpoint", location=base, model_hint=served, api_style="openai"), ev)


def kinds(p) -> list[str]:
    return [x["kind"] for x in p.get("deployment.rogue_indicators") or []]


def price_item(p) -> dict | None:
    return next((x for x in p.get("deployment.rogue_indicators") or [] if x["kind"] == "price_below_reference"), None)


# ---------------------------------------------------------------- A1: the stub fills the store; plan-only; malformed
def test_a1_stub_models_dev_fills_the_store(home, lens):
    log = []
    doc = lens.refdata_update(transport=ref_transport("refdata-modelsdev", log))
    assert [(r["source"], r["status"]) for r in doc["sources"]] == [("creators", "ok"), ("models.dev", "ok")]
    assert doc["requests"] == 1 and len(log) == 1
    method, url, headers, cap = log[0]
    assert method == "GET" and url == URL and cap == 32 * 1024 * 1024
    assert "authorization" not in headers and "x-api-key" not in headers          # no credential at all
    path = home / "refdata.sqlite"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    v = rs.read_view()
    assert v.origin == "store"
    assert ("models.dev", "anthropic/claude-haiku-4-5") in v.models and ("creators", "openai/gpt-4o") in v.models
    assert any(p["source"] == "models.dev" and p["seller"] == "openrouter" for p in v.prices)      # sellers kept
    out = run(lens, "refdata", "status").output
    assert "models.dev" in out and "MIT" in out and "redistributable (declared by the source)" in out


def test_a1_plan_only_sends_nothing_and_writes_no_file(home, lens, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("plan-only sent a request")
    monkeypatch.setattr(ep, "requests_transport", boom)
    r = run(lens, "refdata", "update", "--plan-only")
    assert r.exit_code == 0, r.output
    assert "plan: refdata update: 1 request [refdata:models.dev 1]" in r.output
    assert "credentials: none (reference data needs none)" in r.output and "plan only: nothing was sent" in r.output
    r = run(lens, "refdata", "update", "--plan-only", "--json")
    doc = json.loads(r.output)
    assert doc["targets"][0]["requests_max"] == 1 and doc["targets"][0]["credentials"]["sent"] is False
    assert not (home / "refdata.sqlite").exists() and not list(home.glob("refdata*"))
    r = run(lens, "refdata", "update", "--source", "creators", "--plan-only")
    assert r.exit_code == 0 and not (home / "refdata.sqlite").exists()


def test_a1_malformed_body_skips_the_source_whole_and_keeps_its_rows(home, lens):
    lens.refdata_update(transport=ref_transport("refdata-modelsdev"))
    before = {k: v for k, v in rs.read_view().models.items() if k[0] == "models.dev"}
    doc = lens.refdata_update(transport=ref_transport("refdata-malformed"))
    md = next(r for r in doc["sources"] if r["source"] == "models.dev")
    assert md["status"] == "skipped" and "models" in md["note"]
    rs._CACHE.clear()
    assert {k: v for k, v in rs.read_view().models.items() if k[0] == "models.dev"} == before
    out = run(lens, "refdata", "status").output
    assert "note: models.dev: a provider without a `models` object; source skipped" in out


def test_a1_cli_exit_codes(home, lens, monkeypatch):
    monkeypatch.setattr(ep, "requests_transport", ref_transport("refdata-malformed"))
    r = run(lens, "refdata", "update")
    assert r.exit_code == 1 and "models.dev skipped" in r.output and "creators ok" in r.output
    r = run(lens, "refdata", "update", "--source", "nosuch")
    assert r.exit_code == 2 and "unknown refdata source" in r.output


def _read_port(proc, limit=30.0):
    import select
    end = time.monotonic() + limit
    while time.monotonic() < end:
        ready, _, _ = select.select([proc.stdout], [], [], max(0.0, end - time.monotonic()))
        if not ready:
            break
        ln = proc.stdout.readline()
        if ln.startswith("PORT "):
            return int(ln.split()[1])
        if not ln:
            break
    raise AssertionError("test server did not start")


def test_a1_over_a_socket_with_the_real_transport(home, lens, monkeypatch):
    """`test_server.py --mode refdata-modelsdev` on 127.0.0.1 and the real requests transport (max_bytes per call)."""
    proc = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "test_server.py"), "--mode", "refdata-modelsdev"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        port = _read_port(proc)
        monkeypatch.setenv("MODELLENS_REFDATA_MODELSDEV_URL", f"http://127.0.0.1:{port}/api.json")
        r = run(lens, "refdata", "update", "-v")
        assert r.exit_code == 0, r.output
        assert "models.dev ok" in r.output and "1 request sent" in r.output
    finally:
        proc.terminate()
        proc.wait(timeout=10)


# ---------------------------------------------------------------- A2: units
def test_a2_per_token_prices_skip_the_source_whole(home, lens):
    lens.refdata_update(transport=ref_transport("refdata-modelsdev"))
    before = [p for p in rs.read_view().prices if p["source"] == "models.dev"]
    doc = lens.refdata_update(transport=ref_transport("refdata-pertoken"))
    md = next(r for r in doc["sources"] if r["source"] == "models.dev")
    assert md["status"] == "skipped" and "per-token" in md["note"] and "failed validation" in md["note"]
    rs._CACHE.clear()
    assert [p for p in rs.read_view().prices if p["source"] == "models.dev"] == before


def _body(n: int, bad: int | None = None) -> dict:
    models = {f"m-{i:03d}": {"id": f"m-{i:03d}", "name": f"M {i}", "canonical_model_id": f"acme/m-{i:03d}",
                             "cost": {"input": 1.0 + i / 100, "output": 2.0}} for i in range(n)}
    if bad is not None:
        models[f"m-{bad:03d}"]["cost"]["input"] = 0.0000015          # a per-token figure
    return {"acme": {"id": "acme", "models": models}}


def test_a2_one_bad_row_in_100_is_dropped_with_a_note():
    rows = rv.check_rows(rv.modelsdev_rows(_body(100, bad=42)), "models.dev")
    assert len(rows.prices) == 99 and len(rows.models) == 100
    assert any("acme/m-042" in n and "per-token" in n for n in rows.notes)
    with pytest.raises(rv.SourceSkipped):
        rv.check_rows(rv.modelsdev_rows({"acme": {"models": {
            f"m{i}": {"canonical_model_id": f"acme/m{i}", "cost": {"input": 0.0000015, "output": 2}}
            for i in range(10)}}}), "models.dev")


def test_a2_x100_is_a_systematic_change(home, lens):
    """Revision M5: against the previous accepted prices, and (first import) against creators.yaml."""
    doc = lens.refdata_update(transport=ref_transport("refdata-x100"))       # first import: creators.yaml compares
    md = next(r for r in doc["sources"] if r["source"] == "models.dev")
    assert md["status"] == "skipped" and "median ratio" in md["note"] and "creators.yaml" in md["note"]
    lens.refdata_update(transport=ref_transport("refdata-modelsdev"))
    doc = lens.refdata_update(transport=ref_transport("refdata-x100"))
    md = next(r for r in doc["sources"] if r["source"] == "models.dev")
    assert md["status"] == "skipped" and "previous accepted prices" in md["note"]


def test_a2_first_import_without_overlap_is_accepted_with_a_note(home, lens):
    doc = lens.refdata_update(transport=ref_transport(body=_body(5)))
    md = next(r for r in doc["sources"] if r["source"] == "models.dev")
    assert md["status"] == "ok" and any("no price to compare" in n for n in md["notes"])


# ---------------------------------------------------------------- A3: creators.yaml wins; conflict notes
def _sonnet(price: float) -> dict:
    return {"anthropic": {"id": "anthropic", "models": {"claude-sonnet-4-5": {
        "id": "claude-sonnet-4-5", "name": "Claude Sonnet 4.5", "canonical_model_id": "anthropic/claude-sonnet-4-5",
        "cost": {"input": price, "output": 15}}}}}


def test_a3_creators_win_and_a_conflict_above_10_percent_is_noted(home, lens):
    lens.refdata_update(transport=ref_transport(body=_sonnet(4.00)))
    p = endpoint_profile(lens, "claude-sonnet-4-5", listed("0.000003", "0.000015"))
    ref = p.get("deployment.reference_price")
    assert ref["input"] == 3.0 and ref["source"] == "creators"
    assert ref["conflicts"] == ["models.dev lists input 4 vs creators.yaml 3 USD per 1M tokens for "
                                "anthropic/claude-sonnet-4-5; creators.yaml kept"]
    out = run(lens, "refdata", "show", "claude-sonnet-4-5").output
    assert "conflict: models.dev lists input 4 vs creators.yaml 3" in out
    out = run(lens, "show", p.id).output
    assert "conflict: models.dev lists input 4 vs creators.yaml 3" in out


def test_a3_within_10_percent_no_note(home, lens):
    lens.refdata_update(transport=ref_transport(body=_sonnet(3.20)))
    p = endpoint_profile(lens, "claude-sonnet-4-5")
    assert "conflicts" not in p.get("deployment.reference_price")
    assert "conflict" not in run(lens, "refdata", "show", "claude-sonnet-4-5").output


# ---------------------------------------------------------------- A4: matching
def test_a4_name_match_map_unmap_and_vanished(shipped, lens):
    p = endpoint_profile(lens, "claude-haiku-4.5")
    assert p.get("deployment.reference_model") == {"ref_id": "anthropic/claude-haiku-4-5", "method": "name-match",
                                                   "candidates": []}
    assert p.fields["deployment.reference_model"].sources == ["refdata:name-match"]
    r = run(lens, "refdata", "map", p.id, "anthropic/claude-opus-4-8")         # a models.dev-only ref_id
    assert r.exit_code == 0, r.output
    p = lens.get(p.id)
    assert p.get("deployment.reference_model")["method"] == "user"
    assert p.get("deployment.reference_model")["ref_id"] == "anthropic/claude-opus-4-8"
    assert p.fields["deployment.reference_model"].confidence == 1.0
    run(lens, "refdata", "unmap", p.id)
    assert lens.get(p.id).get("deployment.reference_model")["method"] == "name-match"
    run(lens, "refdata", "map", p.id, "anthropic/claude-opus-4-8")
    # the mapped ref_id vanishes from models.dev: no reference fields, no indicator (revision M2)
    lens.refdata_update(transport=ref_transport("refdata-modelsdev"))
    p = lens.get(p.id)
    for f in rm.FIELDS:
        assert p.get(f) is None
    assert "price_below_reference" not in kinds(p)
    assert "no longer in the reference data" in run(lens, "refdata", "show", p.id).output
    r = run(lens, "refdata", "map", p.id, "nosuch/model")
    assert r.exit_code == 1 and "unknown reference model" in r.output


def test_a4_ambiguous_and_unknown_names_do_not_match(home):
    v = rs.View(origin="snapshot", sources={"x": {"redistributable": True}},
                models={("x", "acme/widget-7b"): {}, ("x", "acme/widget-7b-0501"): {}},
                aliases=[{"source": "x", "ref_id": "acme/widget-7b", "norm": "widget-7b", "alias": "widget-7b",
                          "kind": "own"},
                         {"source": "x", "ref_id": "acme/widget-7b-0501", "norm": "widget-7b", "alias": "widget-7b",
                          "kind": "own"}])
    ev = [Evidence(field="identity.name", value="widget-7b", confidence=0.9, source="endpoint:response.model")]
    m = rm.match(v, ev, None)
    assert m["ref_id"] is None and m["candidates"] == ["acme/widget-7b", "acme/widget-7b-0501"]
    assert rm.reference_evidence(v, ev, None) == []
    ev2 = [Evidence(field="identity.name", value="totally-unknown-1", confidence=0.9, source="endpoint:response.model")]
    assert rm.match(v, ev2, None)["ref_id"] is None


def test_a4_norm():
    assert rv.norm("anthropic/claude-haiku-4.5") == rv.norm("claude-haiku-4-5") == "claude-haiku-4-5"
    assert rv.norm("  Claude Haiku 4.5 ") == "claude-haiku-4-5"
    assert rv.norm("a/b/c:free") == "b/c-free"
    assert rv.norm(None) == ""


# ---------------------------------------------------------------- A5: the price check
@pytest.mark.parametrize("prompt,completion,ratio,fires", [
    ("0.00000025", "0.000001", 0.1, True),       # 10% of 2.50/10.00
    ("0.0000015", "0.000006", 0.6, False),       # 60%
    ("0.000003", "0.000012", 1.2, False),        # 120%
])
def test_a5_listed_share_of_the_creator_price(shipped, lens, prompt, completion, ratio, fires):
    p = endpoint_profile(lens, "openai/gpt-4o", listed(prompt, completion))
    pr = p.get("deployment.price_ratio")
    assert pr["input"] == ratio and pr["output"] == ratio and pr["ref_id"] == "openai/gpt-4o"
    assert ("price_below_reference" in kinds(p)) is fires


def test_a5_unit_not_stated_and_listed_free_are_skipped_with_a_note(shipped, lens):
    p = endpoint_profile(lens, "openai/gpt-4o", listed("0.1", "0.2", unit="not stated"))
    assert p.get("deployment.price_ratio")["skipped"] == "listing unit not stated"
    assert "price_below_reference" not in kinds(p)
    assert "listing unit not stated" in run(lens, "show", p.id).output
    p = endpoint_profile(lens, "openai/gpt-4o", listed("0", "0"), base="http://127.0.0.1:9/free/v1")
    assert p.get("deployment.price_ratio")["skipped"] == {"input": "listed free", "output": "listed free"}
    assert "price_below_reference" not in kinds(p)
    assert "listed free" in run(lens, "show", p.id).output


def test_w1_open_weight_models_are_not_price_checked(shipped, lens):
    """Work review W1 (CON decision): anyone may host open weights, so the creator's price is no floor. A model any
    redistributable source marks open-weight gets no ratio sides and no indicator, and says why."""
    p = endpoint_profile(lens, "alibaba/qwen3.5-27b", listed("0.00000006", "0.0000005"))   # ~20% of 0.30/2.40
    assert p.get("deployment.reference_price")["open_weights"] is True
    pr = p.get("deployment.price_ratio")
    assert pr["skipped"] == "open-weight model: other hosts may price it freely"
    assert "input" not in pr and "output" not in pr
    assert "price_below_reference" not in kinds(p)
    assert "open-weight model" in run(lens, "show", p.id).output
    q = endpoint_profile(lens, "deepseek/deepseek-v4-pro", listed("0.0000001", "0.0000001"),
                         base="http://127.0.0.1:9/ds/v1")          # creators.yaml row; models.dev says open weights
    assert q.get("deployment.reference_price")["open_weights"] is True
    assert "price_below_reference" not in kinds(q)
    g = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"), base="http://127.0.0.1:9/g/v1")
    assert g.get("deployment.reference_price")["open_weights"] is False and "price_below_reference" in kinds(g)


def test_a5_no_reference_no_ratio(home, lens):
    """Revision M3: without a reference price there is no price_ratio (earlier goldens unchanged)."""
    p = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"))
    for f in rm.FIELDS:
        assert p.get(f) is None
    assert not [e for e in p.evidence if e.source.startswith("refdata:") or e.source == "derived:price_ratio"]


def test_a5_probe_over_the_stub_listing(shipped, lens):
    p, _ = lens.probe(BASE, "openai/gpt-4o", "openai", api_key="sk-refdata-test-0123456789abcdef", guardrails=False, transport=rc.stub("refdata-list10"))
    assert p.get("deployment.listed_price")["unit"] == "USD per token"
    assert p.get("deployment.price_ratio")["input"] == 0.1 and "price_below_reference" in kinds(p)
    p, _ = lens.probe("http://127.0.0.1:8/v1", "openai/gpt-4o", "openai", api_key="sk-refdata-test-0123456789abcdef",
                      guardrails=False, transport=rc.stub("refdata-unstated"))
    assert p.get("deployment.price_ratio")["skipped"] == "listing unit not stated"


# ---------------------------------------------------------------- A6: indicator, show, triage, staleness
def test_a6_indicator_show_and_triage(shipped, lens):
    p = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"))
    item = price_item(p)
    assert item["text"] == "listed at 10% of openai's price for openai/gpt-4o (creators, 2026-11-26)"
    assert item["confidence"] == 0.4 and item["source"] == "derived:price_ratio"
    assert not FORBIDDEN.search(item["text"])
    out = run(lens, "show", p.id).output
    assert "Indicators (evidence, not a verdict):" in out and "price_below_reference: listed at 10%" in out
    assert ("price_below_reference" in [k for _, k, _ in triage.RULES]) and triage.TIER["price_below_reference"] == 3
    doc = json.loads(run(lens, "triage", "--json").output)
    row = next(r for r in doc["rows"] if r["id"] == p.id)
    assert row["tier"] == 3 and row["why"] == ["price_below_reference [derived:price_ratio]"]
    order = refine.INDICATOR_KINDS
    assert order.index("price_below_reference") == order.index("listing_contradiction") + 1


def test_a6_stale_reference_adds_a_stable_note(shipped, lens):
    p = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"))
    first = price_item(p)["date"]
    refine.rebuild_at(p, "2027-01-26T00:00:00+00:00")         # 61 days after creators.yaml's read date
    item = price_item(p)
    assert item["text"].endswith("; reference data older than 60 days")
    assert p.get("deployment.price_ratio")["age_days"] == 61
    refine.rebuild_at(p, "2027-01-27T00:00:00+00:00")
    assert price_item(p)["text"] == item["text"] and price_item(p)["date"] == item["date"] != first
    assert p.get("deployment.price_ratio")["age_days"] == 62


def test_a6_refine_set_refuses_the_reference_fields(shipped, lens):
    p = endpoint_profile(lens, "openai/gpt-4o")
    for f in rm.FIELDS:
        r = CliRunner().invoke(cli.main, ["refine", p.id, "--set", f"{f}=1"], obj=lens)
        assert r.exit_code == 2, f
    assert all(f in refine.DERIVED_ONLY and f.startswith(refine.LATEST_WINS) for f in rm.FIELDS)


# ---------------------------------------------------------------- A7: snapshot, no file, no network
def test_a7_price_check_from_the_snapshot_under_local_only(shipped, lens):
    with hooks.local_only("refdata test") as state:
        p = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"))
    assert state["breaches"] == 0 and "price_below_reference" in kinds(p)
    assert p.get("deployment.reference_price")["source"] == "creators"
    assert not (shipped / "refdata.sqlite").exists()
    assert "snapshot" in run(lens, "refdata", "status").output


def test_a7_status_and_show_create_no_file(shipped, lens):
    run(lens, "refdata", "status")
    run(lens, "refdata", "show", "gpt-4o")
    run(lens, "refdata", "diff")
    assert not list(shipped.glob("refdata*")) if shipped.exists() else True


def test_a7_first_write_seeds_from_the_snapshot(shipped, lens):
    p = endpoint_profile(lens, "claude-haiku-4.5")
    run(lens, "refdata", "map", p.id, "anthropic/claude-haiku-4-5")
    v = rs.read_view()
    assert v.origin == "store" and ("models.dev", "anthropic/claude-opus-4-8") in v.models


# ---------------------------------------------------------------- A8: a non-redistributable source stays local
@pytest.fixture
def toyref(monkeypatch):
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.refsources")
    plugins._STATE["key"] = None
    plugins.discover(use_entry_points=False)
    from toyplugins import refsources as tr
    yield tr
    plugins._STATE["key"] = None


def test_a8_sentinel_never_leaves_refdata(shipped, lens, toyref, tmp_path):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    tr = toyref
    doc = lens.refdata_update("sentinel")
    assert doc["sources"][0]["status"] == "ok"
    p = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"))
    q = endpoint_profile(lens, tr.SENTINEL_ALIAS, listed("0.00000025", "0.000001"), base="http://127.0.0.1:9/s/v1")
    assert p.get("deployment.reference_price")["input"] == 2.5          # creators.yaml, never the sentinel price
    assert q.get("deployment.reference_model") is None                   # its ids never reach a profile (M7)
    r = run(lens, "refdata", "map", q.id, tr.SENTINEL_ID)
    assert r.exit_code == 1
    # q's own served id is the sentinel alias (the user's data); the source's ref_id, names and prices never appear
    sentinel = ("777.777", "2.47777", "9.77777", "sentinelvendor", "Sentinel X9", "Sentinel Data", "LicenseRef-test")
    texts = []
    for pid in (p.id, q.id):
        texts.append(run(lens, "show", pid, "--format", "json").output)
        texts.append(run(lens, "show", pid, "--evidence").output)
        texts += [json.dumps(h.model_dump(), default=str) for _, h in lens.profile_history(pid)]
    os.environ["MODELLENS_TOKEN"] = "a8-token-0123456789abcd"
    try:
        client = TestClient(create_app(lens))
        hdr = {"Authorization": "Bearer a8-token-0123456789abcd"}
        for pid in (p.id, q.id):
            texts.append(client.get(f"/models/{pid}?full=1", headers=hdr).text)
        texts.append(client.get("/models", headers=hdr).text)
    finally:
        del os.environ["MODELLENS_TOKEN"]
    for name in ("mll_cyclonedx", "mll_stix"):
        try:
            mod = __import__(name)
        except ImportError:
            continue
        from modellens.plugin_api import ExportContext
        exporter = next(iter(mod.plugin.exporters().values()))
        for pid in (p.id, q.id):
            prof = lens.get(pid)
            texts.append(exporter.export(prof, ExportContext(lens.profile_history(pid), lens, "2026-11-26T00:00:00Z")))
    assert len(texts) >= 12          # with the exporters installed (uv sync --extra cyclonedx --extra stix): 16
    out = tmp_path / "bundle"
    out.mkdir()
    lens.probe(BASE, "openai/gpt-4o", "openai", api_key="sk-refdata-test-0123456789abcdef", guardrails=False, transport=rc.stub("refdata-list10"), intensity=1, contribute=str(out),
               contributor="test")
    bundles = [f.read_text() for f in out.iterdir()]
    assert bundles
    texts += bundles
    for t in texts:
        for s in sentinel:
            assert s not in t
    with pytest.raises(rsnap.NotRedistributable):
        rsnap.build([(rsrc.plugin_sources()[0]["sentinel"][1], tr._rows(None), None, None)], {})
    shown = run(lens, "refdata", "show", tr.SENTINEL_ALIAS).output
    assert tr.SENTINEL_ID in shown and "777.777" in shown
    # core 0.31.1 (plan mll-aa §2): a non-redistributable source's line is the terms' wording, without the licence label
    assert f"Source: {tr.ATTRIBUTION}, fetched " in shown and "(LicenseRef-test)" not in shown
    st = run(lens, "refdata", "status").output
    assert "not redistributable (declared by the source)" in st


def test_a8_plugin_source_names(monkeypatch):
    def load(spec):
        monkeypatch.setenv("MODELLENS_PLUGINS", spec)
        plugins._STATE["key"] = None
        return plugins.discover(use_entry_points=False)
    load("toyplugins.refsources:reserved")
    assert "reserved by the core" in plugins.info_for("toyref3").reason
    load("toyplugins.refsources:badname")
    assert "invalid" in plugins.info_for("toyref4").reason
    load("toyplugins.refsources:plugin,toyplugins.refsources:twin")
    use, withdrawn = rsrc.plugin_sources()
    assert "sentinel" not in use and withdrawn == {"sentinel": ["toyref", "toyref2"]}
    plugins._STATE["key"] = None


def test_snapshot_is_current_valid_and_redistributable_only():
    doc = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert {s["name"] for s in doc["sources"]} == {"creators", "models.dev"}
    assert all(s["redistributable"] is True for s in doc["sources"])
    assert "Copyright (c) 2025 models.dev" in doc["notices"]["models.dev"]
    assert doc["record_sha256"] == "0a93fa52761a70bc4f96eaea50586c3e1abe477ec41cc9c99a0b639b8afad4ef"
    keys = [(m["source"], m["ref_id"]) for m in doc["models"]]
    assert len(keys) == len(set(keys))
    for p in doc["prices"]:
        assert p["seller"] == rv.vendor_of(p["ref_id"])                    # creator prices only
        for k in ("input", "output", "cache_read", "cache_write"):
            assert rv.price_problem(p[k], optional=k.startswith("cache")) is None
        if p["source"] == "creators":
            assert p["source_url"].startswith("https://") and rv.ok_date(p["retrieved_at"])
    assert not [a for a in doc["aliases"] if a["kind"] == "seller"]
    import hashlib
    notices = (ROOT / "THIRD_PARTY_NOTICES").read_text(encoding="utf-8")
    assert hashlib.sha256(SNAPSHOT.read_bytes()).hexdigest() in notices and "Copyright (c) 2025 models.dev" in notices
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "refdata_snapshot.py"), str(RECORD), "--check"],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr


def test_recorded_body_validates_without_a_skip():
    body = json.loads(gzip.decompress((RECORD / "api.json.gz").read_bytes()))
    rows = rv.check_rows(rv.modelsdev_rows(body, rv.creator_keys(rsrc.creators_loaded())), "models.dev")
    assert len(rows.models) > 250 and len(rows.prices) > 5000
    assert not [n for n in rows.notes if n.startswith("price row")]


def test_wheel_contains_the_refdata_files(tmp_path):
    """Revision M1c: creators.yaml and snapshot.json are package data (built offline from a copy of the tree)."""
    if shutil.which("uv") is None:
        pytest.skip("uv not on PATH")
    src = tmp_path / "src"
    shutil.copytree(ROOT / "modellens", src / "modellens", ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("pyproject.toml", "README.md", "LICENSE"):
        if (ROOT / f).exists():
            shutil.copy(ROOT / f, src / f)
    text = (src / "pyproject.toml").read_text().replace('members = ["plugins/*"]', "members = []")
    (src / "pyproject.toml").write_text(text)
    r = subprocess.run(["uv", "build", "--wheel", "--offline", "--no-config", "-o", str(tmp_path / "dist"), str(src)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        pytest.skip(f"offline wheel build not possible here: {r.stderr[-300:]}")
    import zipfile
    names = zipfile.ZipFile(next((tmp_path / "dist").glob("*.whl"))).namelist()
    assert "modellens/refdata/creators.yaml" in names and "modellens/refdata/snapshot.json" in names


# ---------------------------------------------------------------- robustness (RULES 15)
@pytest.mark.quiet
def test_validator_on_a_30_mib_hostile_body_is_time_boxed():
    filler = "x" * 2000
    provs = {}
    i = 0
    size = 0
    while size < 30 * 1024 * 1024:
        models = {}
        for j in range(200):
            mid = f"m{i}-{j}"
            models[mid] = {"id": mid, "name": f"\x1b[31m{filler}‮" if j % 3 else 10 ** 30,
                           "canonical_model_id": f"p{i}/{mid}" if j % 5 else f"../{mid}" * 40,
                           "family": [1, 2], "release_date": "9999-99-99", "knowledge": "2024-13",
                           "open_weights": "yes",
                           "cost": {"input": j / 7, "output": "NaN" if j % 11 == 0 else 1e400 if j % 13 == 0 else 2,
                                    "cache_read": -1 if j % 17 == 0 else None, "tiers": [[[]]] * 50}}
        provs[f"p{i}"] = {"id": f"p{i}", "models": models}
        size += len(json.dumps(models))
        i += 1
    raw = json.dumps(provs)
    assert len(raw) > 30 * 1024 * 1024
    t0 = time.perf_counter()
    body = ep.parse_body(raw.encode(), False)
    try:
        rv.check_rows(rv.modelsdev_rows(body), "models.dev")
    except rv.SourceSkipped:
        pass
    assert time.perf_counter() - t0 < 60


def test_body_over_32_mib_skips_the_source(home, lens):
    big = {"acme": {"models": {f"m{i}": {"canonical_model_id": f"acme/m{i}", "name": "y" * 4000}
                               for i in range(9000)}}}
    doc = lens.refdata_update("models.dev", transport=ref_transport(body=big))
    md = doc["sources"][0]
    assert md["status"] == "skipped" and "size cap" in md["note"]


def test_redirect_and_http_errors_fail_without_retry(home, lens):
    calls = []

    def t(method, url, headers, body, max_bytes=None):
        calls.append(url)
        return 307, {"location": "https://evil.example/api.json"}, {}
    doc = lens.refdata_update("models.dev", transport=t)
    assert doc["sources"][0]["status"] == "skipped" and "redirect not followed" in doc["sources"][0]["note"]
    assert calls == [URL]
    calls.clear()
    doc = lens.refdata_update("models.dev", transport=lambda m, u, h, b, max_bytes=None: (calls.append(u) or
                                                                                            (503, {}, {})))
    assert doc["sources"][0]["status"] == "skipped" and "HTTP 503" in doc["sources"][0]["note"] and len(calls) == 1


def test_diff_lists_the_last_update(home, lens):
    lens.refdata_update(transport=ref_transport(body=_sonnet(3.20)))
    lens.refdata_update(transport=ref_transport(body=_sonnet(3.10)))
    out = run(lens, "refdata", "diff").output
    assert "models.dev (update" in out and "1 changed" in out and "anthropic/claude-sonnet-4-5 price history" in out
    doc = json.loads(run(lens, "refdata", "diff", "--json").output)
    assert {u["source"] for u in doc["updates"]} == {"creators", "models.dev"}
    v = rs.read_view()
    assert [p["input"] for p in v.prices if p["source"] == "models.dev"] == [3.1]


def test_update_reapplies_and_saves_only_changed_profiles(shipped, lens):
    a = endpoint_profile(lens, "openai/gpt-4o", listed("0.00000025", "0.000001"))
    b = endpoint_profile(lens, "qwen2.5-0.5b-instruct", base="http://127.0.0.1:9/q/v1")
    doc = lens.refdata_update("creators")
    assert doc["profiles_updated"] == []                  # the seeded store gives the same evidence
    assert len(lens.store.history(a.id)) == len(lens.store.history(b.id))


def test_mll_gui_routes_refdata_update_through_its_plan():
    tree = __import__("modellens.plugin_api", fromlist=["command_tree"]).command_tree()
    cmds = {tuple(c["path"]): c for g in tree for c in g["commands"]}
    assert cmds[("refdata", "update")]["sends_requests"] is True
    assert all(cmds[("refdata", n)]["sends_requests"] is False for n in ("status", "show", "diff", "map", "unmap"))
