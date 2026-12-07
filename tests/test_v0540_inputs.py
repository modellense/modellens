# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0: input types from models.dev, kilo-gateway.

Offline: models.dev rows come from the recorded reply (the shipped snapshot) or a fixed body; every test has its own
MODELLENS_HOME (the conftest sets one) and opts into the shipped snapshot explicitly.
"""
from __future__ import annotations

import gzip
import json
import sqlite3
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, endpoints, inputs, plugin_api
from modellens.refdata import snapshot as rsnap
from modellens.refdata import sources as rsrc
from modellens.refdata import store as rs
from modellens.refdata import validate as rv
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "modellens" / "refdata" / "snapshot.json"
RECORD = ROOT / "tests" / "fixtures" / "fld" / "records" / "modelsdev-2026-11-26"
BASE = "http://127.0.0.1:9/v1"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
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


def run(lz, *args):
    return CliRunner().invoke(cli.main, list(args), obj=lz, catch_exceptions=False)


def media(**st) -> Evidence:
    return Evidence(field="deployment.media_support", confidence=0.9, source="probe:media",
                    value={k: {"status": v, "date": "2026-12-08"} for k, v in st.items()})


def profile(lz, served: str, *extra: Evidence, base: str = BASE):
    ev = [Evidence(field="identity.name", value=served, confidence=0.9, source="endpoint:response.model"), *extra]
    return lz._upsert(Target(kind="endpoint", location=base, model_hint=served, api_style="openai"), ev)


def body(modalities) -> dict:
    return {"openai": {"id": "openai", "models": {"gpt-x": {
        "id": "gpt-x", "name": "GPT X", "canonical_model_id": "openai/gpt-x", "modalities": modalities,
        "cost": {"input": 1, "output": 2}}}}}


# ---------------------------------------------------------------- the reader's allow-list
def test_reader_keeps_allow_listed_kinds_and_counts_the_rest():
    rows = rv.check_rows(rv.modelsdev_rows(body({"input": ["text", "image", "hologram", 7, "pdf"],
                                                 "output": ["text", "smell"], "extra": ["x"]})), "models.dev")
    got = {(m["side"], m["kind"]) for m in rows.modalities}
    assert got == {("input", "text"), ("input", "image"), ("input", "pdf"), ("output", "text")}
    assert rows.modalities_dropped == 3
    assert any("3 modality value(s) dropped" in n for n in rows.notes)
    assert "hologram" not in json.dumps(rows.modalities) + " ".join(rows.notes)      # never kept raw


def test_reader_bad_shapes_and_caps():
    assert rv.modelsdev_rows(body(None)).modalities == []
    r = rv.modelsdev_rows(body("text,image"))
    assert r.modalities == [] and r.modalities_dropped == 1
    r = rv.modelsdev_rows(body({"input": ["text"] * 40}))
    assert r.modalities_dropped == 40 - rv.MODALITY_VALUES
    c = rv.check_rows(rv.RefRows(models=[{"ref_id": "a/b"}], modalities=[
        {"ref_id": "a/b", "side": "input", "kind": "image"}, {"ref_id": "a/b", "side": "sideways", "kind": "text"},
        {"ref_id": "z/z", "side": "input", "kind": "text"}, "junk"]), "plug")
    assert c.modalities == [{"ref_id": "a/b", "side": "input", "kind": "image"}] and c.modalities_dropped == 3


def test_store_writes_modalities_and_logs_the_dropped_count(home, tmp_path):
    home.mkdir(parents=True)
    con = rs.connect_rw()
    try:
        md = next(s for s in rsrc.builtin() if s.name == "models.dev")
        rows = rv.check_rows(rv.modelsdev_rows(body({"input": ["text", "image", "odd"], "output": ["text"]})),
                             "models.dev")
        rs.update_source(con, md, rows, "2026-12-08T10:00:00+00:00")
        detail = json.loads(con.execute("SELECT detail FROM update_log").fetchone()[0])
    finally:
        con.close()
    assert detail["modalities_dropped"] == 1
    rs._CACHE.clear()
    v = rs.read_view()
    assert {(x["side"], x["kind"]) for x in v.modalities if x["ref_id"] == "openai/gpt-x"} == {
        ("input", "text"), ("input", "image"), ("output", "text")}


def test_a_store_from_before_0540_opens_and_shows_no_modalities(home):
    home.mkdir(parents=True)
    old = rs.SCHEMA.replace("CREATE TABLE IF NOT EXISTS modality(source TEXT, ref_id TEXT, side TEXT, kind TEXT);", "")
    assert "modality" not in old
    con = sqlite3.connect(home / "refdata.sqlite")
    con.executescript(old)
    con.execute("INSERT INTO source VALUES ('models.dev','MIT','x',1,NULL,NULL,NULL)")
    con.execute("INSERT INTO model VALUES ('models.dev','openai/gpt-4o','openai','GPT-4o',NULL,NULL,NULL,NULL,NULL)")
    con.commit()
    con.close()
    rs._CACHE.clear()
    v = rs.read_view()
    assert v.origin == "store" and v.modalities == []
    assert inputs.listed(v, "openai/gpt-4o") == []
    con = rs.connect_rw()                          # the next write adds the table (CREATE TABLE IF NOT EXISTS)
    con.close()
    names = {r[0] for r in sqlite3.connect(home / "refdata.sqlite").execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert "modality" in names


def test_snapshot_carries_modalities_from_the_record_only():
    doc = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    mods = doc["modalities"]
    assert mods and {x["source"] for x in mods} == {"models.dev"}
    assert all(x["kind"] in rv.MODALITY_KINDS and x["side"] in rv.MODALITY_SIDES for x in mods)
    refs = {m["ref_id"] for m in doc["models"]}
    assert all(x["ref_id"] in refs for x in mods)
    assert {(x["side"], x["kind"]) for x in mods if x["ref_id"] == "openai/gpt-4o"} >= {("input", "text"),
                                                                                         ("input", "image")}
    # rebuilt from the recording in memory: equal to the committed file (scripts/refdata_snapshot.py --check is run by
    # tests/test_refdata.py)
    import importlib.util
    spec = importlib.util.spec_from_file_location("refdata_snapshot", ROOT / "scripts" / "refdata_snapshot.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.make(RECORD) == SNAPSHOT.read_text(encoding="utf-8")
    raw = json.loads(gzip.decompress((RECORD / "api.json.gz").read_bytes()))
    assert isinstance(raw, dict)


def test_a_non_redistributable_source_never_gives_listed_kinds():
    v = rs.View(origin="store", sources={"aa": {"redistributable": False}, "models.dev": {"redistributable": True}},
                modalities=[{"source": "aa", "ref_id": "x/y", "side": "input", "kind": "video"},
                            {"source": "models.dev", "ref_id": "x/y", "side": "input", "kind": "text"}])
    assert inputs.listed(v, "x/y") == [("text", "models.dev")]
    assert inputs.listed_display(v, "x/y", "input") == [("text", "models.dev"), ("video", "aa")]


# ---------------------------------------------------------------- profile inputs
def test_measured_beats_listed_per_kind(shipped, lens):
    p = profile(lens, "gpt-4o", media(**{"image-in": "refused", "audio-in": "supported"}))
    assert p.get("deployment.reference_model")["ref_id"] == "openai/gpt-4o"
    got = inputs.profile_inputs(p)
    assert got == [{"kind": "text", "state": "yes", "source": "models.dev"},
                   {"kind": "image", "state": "no", "source": "measured"},
                   {"kind": "audio", "state": "yes", "source": "measured"},
                   {"kind": "pdf", "state": "yes", "source": "models.dev"}]
    assert plugin_api.profile_inputs(p) == got
    assert inputs.line(got) == ("  inputs: text (models.dev), no image (measured), audio (measured), pdf (models.dev) "
                                "(evidence, not a verdict)")
    p2 = profile(lens, "gpt-4o", media(**{"image-in": "unknown"}), base="http://127.0.0.1:9/w/v1")
    assert {"kind": "image", "state": "yes", "source": "models.dev"} in inputs.profile_inputs(p2)


def test_chat_alone_never_prints_the_line(home, lens):
    p = profile(lens, "no-such-model-zz", Evidence(field="deployment.reply_models", confidence=0.8,
                                                   source="measure:replies",
                                                   value={"replies": 3, "models": [{"model": "m", "count": 3}]}))
    got = inputs.profile_inputs(p)
    assert got == [{"kind": "text", "state": "yes", "source": "chat"}]
    assert inputs.line(got) is None
    assert "inputs:" not in run(lens, "show", p.id).output


def test_never_raises_on_garbage():
    class Bad:
        def get(self, *a, **k):
            raise RuntimeError("boom")
    assert plugin_api.profile_inputs(Bad()) == [] and plugin_api.profile_inputs(None) == []
    assert inputs.line([]) is None


def test_show_prints_inputs_and_json_is_unchanged(shipped, lens):
    p = profile(lens, "gpt-4o", media(**{"audio-in": "supported"}))
    out = run(lens, "show", p.id).output
    assert "  inputs: text (models.dev), image (models.dev), audio (measured), pdf (models.dev)" in out
    doc = run(lens, "show", p.id, "--format", "json").output
    assert "inputs" not in json.loads(doc) and "models.dev)" not in doc
    bare = profile(lens, "no-such-model-zz", base="http://127.0.0.1:9/n/v1")
    assert "inputs:" not in run(lens, "show", bare.id).output


def test_refdata_show_prints_inputs_and_outputs(shipped, lens):
    out = run(lens, "refdata", "show", "gpt-4o").output
    assert "  inputs: text (models.dev), image (models.dev), pdf (models.dev)" in out
    assert "  outputs: text (models.dev)" in out
    j = json.loads(run(lens, "refdata", "show", "gpt-4o", "--json").output)
    assert "modalities" not in json.dumps(j) and "inputs" not in j["reference"]


# ---------------------------------------------------------------- S6: kilo-gateway, tiers
def test_kilo_gateway_entry_from_the_pages():
    e = {x.name: x for x in endpoints.load(user=False)[0]}
    k = e["kilo-gateway"]
    assert (k.base_url, k.api_style, k.auth, k.docs, k.kind, k.local) == (
        "https://ai-gateway.kilo.ai/api/v1", "openai", "bearer", "https://kilo.ai/docs/gateway", "router", False)
    assert e["kilo"].base_url == "https://api.kilo.ai/api/gateway"          # the owner's entry stays


def test_tiers_ovh_and_kilo_rows_after_revised_m10():
    """OVH is an anonymous-only row, Kilo a `:free` tagged row (details in
    tests/test_v0540_tiers_anon.py)."""
    text = (ROOT / "modellens" / "free" / "tiers.yaml").read_text(encoding="utf-8")
    doc = yaml.safe_load(text)
    assert {r["provider"] for r in doc["tiers"]} == {"gemini", "ovhcloud", "kilo-gateway"}
    from modellens.free import tiers
    assert tiers.load() is not None


def test_snapshot_builder_refuses_non_redistributable_modalities_too():
    src = rsrc.RefSource("x", "L", "A", False, lambda c: None, lambda r: r)
    with pytest.raises(rsnap.NotRedistributable):
        rsnap.build([(src, rv.RefRows(), None, None)], {})
