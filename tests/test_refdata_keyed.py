# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.31.1 (plan mll-aa 0.1.0 §2 and revisions M1-M6): the refdata interface patch, with a toy keyed,
non-redistributable source (tests/toyplugins/keyedref.py). mll-aa's own acceptance tests (A1-A5) live in
plugins/mll-aa/tests; A6 (0.31.0's bytes without it) in tests/test_refdata_golden.py.

Offline: models.dev from `scripts/test_server.py` in process, the toy source from a fake transport; every test has its
own MODELLENS_HOME."""
from __future__ import annotations

import json
import math

import pytest

from modellens import plugins
from modellens import refdata as rd
from modellens.refdata import snapshot as rsnap
from modellens.refdata import sources as rsrc
from modellens.refdata import store as rs
from modellens.refdata import validate as rv
from test_refdata import URL, endpoint_profile, home, lens, ref_transport, run  # noqa: F401  (fixtures)

KEY = "sk-toyref-SENTINEL-0123456789abcdefXYZ"
TOY = "http://127.0.0.1:9/toy/models"


@pytest.fixture
def keyed(monkeypatch, home):
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.keyedref")
    monkeypatch.setenv("MLL_TOY_REF_KEY", KEY)
    plugins._STATE["key"] = None
    plugins.discover(use_entry_points=False)
    from toyplugins import keyedref as kr
    kr.BEHAVIOUR.update(mode="ok", rows=None)
    yield kr
    kr.BEHAVIOUR.update(mode="ok", rows=None)
    plugins._STATE["key"] = None


def transport(log):
    """models.dev from the stub; the toy URL answers 200 with an empty object; every call logged with its headers."""
    md = ref_transport("refdata-modelsdev")

    def t(method, url, headers, body, max_bytes=None):
        log.append((method, url, dict(headers)))
        if url.startswith(TOY):
            return 200, {}, {}
        return md(method, url, headers, body, max_bytes=max_bytes)
    return t


def toy_result(doc):
    return next(r for r in doc["sources"] if r["source"] == "toykey")


# ---------------------------------------------------------------- RefSource: credential, min_requests, discovery
def test_keyed_source_is_refused_unless_https_or_loopback_and_well_formed(monkeypatch):
    def load(spec):
        monkeypatch.setenv("MODELLENS_PLUGINS", spec)
        plugins._STATE["key"] = None
        plugins.discover(use_entry_points=False)
    load("toyplugins.keyedref:cleartext")
    assert "https" in plugins.info_for("toykeyed2").reason and "loopback" in plugins.info_for("toykeyed2").reason
    load("toyplugins.keyedref:badheader")
    assert "header" in plugins.info_for("toykeyed3").reason
    load("toyplugins.keyedref:badmin")
    assert "min_requests" in plugins.info_for("toykeyed4").reason
    load("toyplugins.keyedref:withquery")
    assert "query" in plugins.info_for("toykeyed5").reason
    load("toyplugins.keyedref")
    assert plugins.info_for("toykeyed").status == "loaded"
    plugins._STATE["key"] = None


def test_caps_20_per_update_10_per_source():
    assert rd.REQUEST_CAP == 20 and rd.SOURCE_REQUEST_CAP == 10
    from toyplugins import keyedref as kr
    bad = type("_P", (), {"refdata_sources": lambda self: [kr.source(requests=11)]})()
    assert "0-10" in rsrc.validated(bad)[1]


# ---------------------------------------------------------------- M1: one plan part per network source
def test_plan_one_part_per_source_with_its_own_credential_origin(keyed, lens):
    r = run(lens, "refdata", "update", "--plan-only")
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    assert lines[:4] == ["plan: refdata update (part 1 of 2): 1 request [refdata:models.dev 1]",
                         "credentials: none (reference data needs none)",
                         "plan: refdata update (part 2 of 2): 1–2 requests [refdata:toykey 1–2]",
                         "credentials: x-api-key → http://127.0.0.1:9/toy/models"]
    r = run(lens, "refdata", "update", "--plan-only", "--json")
    doc = json.loads(r.output)
    t = doc["targets"][1]
    assert t["credentials"] == {"sent": True, "scheme": "http", "host": "127.0.0.1", "port": 9,
                                "path_prefix": "/toy/models", "header": "x-api-key"}
    assert (t["requests_min"], t["requests_max"]) == (1, 2)
    assert KEY not in r.output
    assert not list(keyed and __import__("pathlib").Path(rs._home_path()).parent.glob("refdata*"))
    r = run(lens, "refdata", "update", "--source", "models.dev", "--plan-only")
    assert r.output.splitlines()[:2] == ["plan: refdata update: 1 request [refdata:models.dev 1]",
                                         "credentials: none (reference data needs none)"]


def test_key_not_set_plans_and_sends_nothing_for_that_source(keyed, lens, monkeypatch):
    monkeypatch.delenv("MLL_TOY_REF_KEY")
    r = run(lens, "refdata", "update", "--source", "toykey", "--plan-only")
    assert r.output.splitlines()[:2] == ["plan: refdata update: 0 requests [refdata:toykey 0]",
                                         "credentials: none (MLL_TOY_REF_KEY not set)"]
    log = []
    monkeypatch.setattr("modellens.detectors.endpoint.requests_transport", transport(log))
    r = run(lens, "refdata", "update", "--source", "toykey")
    assert r.exit_code == 1 and "key not set (MLL_TOY_REF_KEY)" in r.output and log == []
    r = run(lens, "refdata", "update")                 # the other sources still run; a missing key is not a failure
    assert r.exit_code == 0, r.output
    assert "toykey skipped: key not set" in r.output and [u for _, u, _ in log] == [URL]


# ---------------------------------------------------------------- M2/M3: one client per source, bound to count and origin
def test_key_goes_only_to_its_own_source(keyed, lens):
    log = []
    doc = lens.refdata_update(transport=transport(log))
    assert toy_result(doc)["status"] == "ok" and doc["requests"] == 2
    by = {u.split("?")[0]: h for _, u, h in log}
    assert by[TOY]["x-api-key"] == KEY and "authorization" not in by[TOY]
    assert KEY not in json.dumps(by[URL])


@pytest.mark.parametrize("mode,sent", [("extra", 2), ("elsewhere", 0)])
def test_a_source_that_sends_more_or_elsewhere_stores_nothing(keyed, lens, mode, sent):
    lens.refdata_update("toykey", transport=transport([]))
    before = {k: v for k, v in rs.read_view().models.items() if k[0] == "toykey"}
    keyed.BEHAVIOUR["mode"] = mode
    log = []
    keyed.BEHAVIOUR["rows"] = lambda: rv.RefRows(models=[{"ref_id": "toyvendor/new-1"}])
    doc = lens.refdata_update("toykey", transport=transport(log))
    r = toy_result(doc)
    assert r["status"] == "failed" and "RequestBudget" in r["note"] and len(log) == sent == doc["requests"]
    rs._CACHE.clear()
    assert {k: v for k, v in rs.read_view().models.items() if k[0] == "toykey"} == before


@pytest.mark.parametrize("path", ["/toy/models/../../admin", "/toy/models/%2e%2e/admin", "/toy/models/./x",
                                  "/toy/models/%2E/x", "/toy/models/.%2e/x", "/toy/models/x/..", "/toy/./models"])
def test_same_origin_refuses_dot_segments(path):
    """Work review fix: a dot segment (or its percent-encoded form) could take the key to another path on the host."""
    from modellens.service import _same_origin
    assert _same_origin(TOY, f"http://127.0.0.1:9{path}") is False
    assert _same_origin(TOY, f"{TOY}?page=2") and _same_origin(TOY, f"{TOY}/sub")


def test_the_key_is_scrubbed_from_notes_and_never_stored(keyed, lens, home):
    def t(method, url, headers, body, max_bytes=None):
        raise ConnectionError(f"boom while sending {headers.get('x-api-key')}")
    doc = lens.refdata_update("toykey", transport=t)
    assert toy_result(doc)["status"] == "failed" and KEY not in json.dumps(doc)
    lens.refdata_update("toykey", transport=transport([]))
    for f in home.glob("refdata*"):
        assert KEY.encode() not in f.read_bytes()
    out = run(lens, "refdata", "status").output + run(lens, "refdata", "status", "--json").output
    assert KEY not in out


# ---------------------------------------------------------------- speeds and facts
def test_speeds_and_facts_are_validated_stored_and_replaced_whole(keyed, lens):
    lens.refdata_update("toykey", transport=transport([]))
    v = rs.read_view()
    assert [(s["ref_id"], s["statistic"], s["tokens_per_s"], s["ttft_s"]) for s in v.speeds] == [
        ("toyvendor/toy-only-1", "mean", 123.4, 0.56)]
    assert [(f["ref_id"], f["key"], f["value"], f["version"]) for f in v.facts] == [
        ("toyvendor/toy-only-1", "toy_index", 42.5, "3")]
    keyed.BEHAVIOUR["rows"] = lambda: rv.RefRows(models=[{"ref_id": "toyvendor/toy-only-1"}],
                                                 facts=[{"ref_id": "toyvendor/toy-only-1", "key": "other", "value": 1}])
    lens.refdata_update("toykey", transport=transport([]))
    rs._CACHE.clear()
    v = rs.read_view()
    assert v.speeds == [] and [f["key"] for f in v.facts] == ["other"]


def test_check_rows_drops_bad_speeds_and_facts_with_notes():
    rid = "toyvendor/m"
    rows = rv.RefRows(models=[{"ref_id": rid}], speeds=[
        {"ref_id": rid, "statistic": "mean", "tokens_per_s": 50.0, "ttft_s": 0.4},
        {"ref_id": rid, "statistic": "p99", "tokens_per_s": 1.0},
        {"ref_id": rid, "statistic": "median", "tokens_per_s": 100001.0},
        {"ref_id": rid, "statistic": "median", "ttft_s": 3601},
        {"ref_id": rid, "statistic": "median", "tokens_per_s": None, "ttft_s": None},
        {"ref_id": "nosuch/x", "statistic": "mean", "tokens_per_s": 1.0}],
        facts=[{"ref_id": rid, "key": "ok_key", "value": 1.5, "version": 4.1},
               {"ref_id": rid, "key": "Bad-Key", "value": 1},
               {"ref_id": rid, "key": "nan_val", "value": math.nan},
               {"ref_id": rid, "key": "bool_val", "value": True},
               {"ref_id": rid, "key": "text_val", "value": "12"}])
    out = rv.check_rows(rows, "toykey")
    assert [(s["statistic"], s["tokens_per_s"]) for s in out.speeds] == [("mean", 50.0)]
    assert [(f["key"], f["version"]) for f in out.facts] == [("ok_key", "4.1")]
    assert sum("speed row" in n for n in out.notes) == 5 and sum("fact row" in n for n in out.notes) == 4


def test_snapshot_never_carries_speeds_or_facts():
    from toyplugins import keyedref as kr
    src = kr.source(redistributable=True, credential=None)
    rows = rv.check_rows(kr.default_rows(), "toykey")
    doc = rsnap.build([(src, rows, "2026-11-26", "2026-11-26")], {})
    text = rsnap.dumps(doc)
    assert "speeds" not in doc and "facts" not in doc and "123.4" not in text and "toy_index" not in text


# ---------------------------------------------------------------- conflicts, attribution, labels, status
def test_conflict_with_a_lower_source_names_creators_yaml_and_stays_display_only(keyed, lens):
    lens.refdata_update(transport=transport([]))
    out = run(lens, "refdata", "show", "claude-sonnet-4-5").output
    assert ("conflict: toykey lists input 4 vs creators.yaml 3 USD per 1M tokens for anthropic/claude-sonnet-4-5; "
            "creators.yaml kept") in out
    assert out.rstrip().splitlines()[-1].startswith("Source: Toy Keyed Data (test only), fetched ")
    assert "(LicenseRef-toy)" not in out
    p = endpoint_profile(lens, "claude-sonnet-4-5")
    ref = p.get("deployment.reference_price")
    assert ref["source"] == "creators" and "conflicts" not in ref       # never from a non-redistributable source


def test_show_prints_facts_and_speeds_under_the_sources_labels(keyed, lens):
    lens.refdata_update("toykey", transport=transport([]))
    out = run(lens, "refdata", "show", "toy-only-1").output
    assert "  Toy Data (Toy Index v3) [toykey]: toy_index 42.5" in out
    assert "  Speed (mean, toy) [toykey]: 123.4 output tokens/s, time to first token 0.56 s" in out
    assert out.rstrip().splitlines()[-1].startswith("Source: Toy Keyed Data (test only), fetched ")
    doc = json.loads(run(lens, "refdata", "show", "toy-only-1", "--json").output)
    ref = doc["reference"]
    assert ref["speeds"] == [{"source": "toykey", "statistic": "mean", "tokens_per_s": 123.4, "ttft_s": 0.56,
                              "as_of": None, "retrieved_at": ref["speeds"][0]["retrieved_at"]}]
    toyfacts = next(f for f in ref["facts"] if f["source"] == "toykey")
    assert toyfacts["values"] == {"toy_index": 42.5} and toyfacts["version"] == "3"
    assert doc["attribution"][0].startswith("Source: Toy Keyed Data (test only), fetched ")


def test_status_says_whether_the_key_is_set_never_its_value(keyed, lens, monkeypatch):
    out = run(lens, "refdata", "status").output
    assert "toykey" in out and "key set" in out and KEY not in out
    rows = json.loads(run(lens, "refdata", "status", "--json").output)["sources"]
    assert next(r for r in rows if r["name"] == "toykey")["key"] == "set"
    assert all("key" not in r for r in rows if r["name"] != "toykey")
    monkeypatch.delenv("MLL_TOY_REF_KEY")
    assert "key not set" in run(lens, "refdata", "status").output


# ---------------------------------------------------------------- M5: re-homing
def _rows(*models):
    """(ref_id, aliases [(alias, kind)], input price) per model; every row kind given for each."""
    out = rv.RefRows()
    for rid, aliases, price in models:
        out.models.append({"ref_id": rid, "name": rid})
        out.aliases += [{"ref_id": rid, "alias": a, "kind": k} for a, k in aliases]
        out.prices.append({"ref_id": rid, "seller": rid.split("/")[0], "input": price, "output": price})
        out.speeds.append({"ref_id": rid, "statistic": "mean", "tokens_per_s": price * 10})
        out.facts.append({"ref_id": rid, "key": "toy_index", "value": price})
    return out


def test_rehoming_moves_every_row_kind_only_on_one_target_of_the_same_vendor(keyed, lens):
    keyed.BEHAVIOUR["rows"] = lambda: _rows(
        ("anthropic/sonnet-x", [("Claude Sonnet 4.5", "name")], 3.1),          # -> anthropic/claude-sonnet-4-5
        ("otherco/claude-haiku-4-5", [], 1.1),                                 # vendor differs: stays
        ("openai/combo", [("gpt-4o", "own"), ("gpt-4o-mini", "own")], 2.2),    # two targets: stays
        ("xai/g1", [("grok-4.7", "own")], 3.3), ("xai/g2", [("grok-4.7", "own")], 3.4),   # same target twice: stay
        ("google/gem25f", [("gemini-2.5-flash", "own")], 0.3))                 # models.dev only: after its update
    lens.refdata_update("creators")
    lens.refdata_update("toykey", transport=transport([]))
    v = rs.read_view()
    toy = {rid for (src, rid) in v.models if src == "toykey"}
    assert toy == {"anthropic/claude-sonnet-4-5", "otherco/claude-haiku-4-5", "openai/combo", "xai/g1", "xai/g2",
                   "google/gem25f"}
    for kind in (v.prices, v.speeds, v.facts):
        assert {x["ref_id"] for x in kind if x["source"] == "toykey"} == toy
    assert any(a["source"] == "toykey" and a["ref_id"] == "anthropic/claude-sonnet-4-5" and a["alias"] ==
               "anthropic/sonnet-x" for a in v.aliases)                       # its own id kept as an alias
    sonnet = next(p for p in v.prices if p["source"] == "toykey" and p["ref_id"] == "anthropic/claude-sonnet-4-5")
    assert sonnet["seller"] == "anthropic"
    lens.refdata_update("models.dev", transport=transport([]))               # no toy request: re-homed from its rows
    rs._CACHE.clear()
    v = rs.read_view()
    assert ("toykey", "google/gemini-2.5-flash") in v.models and ("toykey", "google/gem25f") not in v.models
    con = __import__("sqlite3").connect(rs._home_path())
    try:                                                                      # the stored rows keep the source's ids
        assert con.execute("SELECT count(*) FROM model WHERE source='toykey' AND ref_id='google/gem25f'").fetchone()[0]
    finally:
        con.close()
