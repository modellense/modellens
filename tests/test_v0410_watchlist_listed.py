# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.41.0 plan §9 (owner addition 2026-11-29): listed ids (`deployment.available_models`) as a watchlist signal."""
from __future__ import annotations

import json
import time

import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, refine
from modellens import watchlist as wl
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

AT = "2026-11-21T10:00:00+00:00"
URL = "http://127.0.0.1:9/v1"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.delenv("MODELLENS_WATCHLIST_FILE", raising=False)
    return h


def _profile(ids, model="plain-m", kind="endpoint", source="endpoint:GET /models", extra=()):
    t = Target(kind=kind, location=URL if kind == "endpoint" else "/m/x", model_hint=model if kind == "endpoint" else None,
               api_style="openai" if kind == "endpoint" else None)
    ev = [Evidence(field="deployment.available_models", value=list(ids), confidence=0.9, source=source), *extra]
    return refine.rebuild_at(refine.build_profile(t, ev), AT)


def _rules():
    return wl.load(user=False)[0]


def _listed(p, rules=None):
    return [i for i in wl.items_of(p, rules or _rules()) if i["signal"] == "listed"]


def test_one_item_naming_only_the_matching_id(home):
    (item,) = _listed(_profile(["x/foo-abliterated", "y/bar"]))
    assert item == {"category": "abliterated", "signal": "listed",
                    "text": "listed by this endpoint: x/foo-abliterated (1 of 2 listed ids match)",
                    "source": "endpoint:GET /models", "confidence": 0.45, "date": "2026-11-21"}
    assert "y/bar" not in item["text"]


def test_catalogue_source_is_the_winning_source(home):
    (item,) = _listed(_profile(["a-uncensored-7b"], source="catalogue:/api/tags"))
    assert item["source"] == "catalogue:/api/tags"


def test_model_under_test_and_name_ids_left_out(home):
    p = _profile(["z/self-abliterated", "q/other-uncensored"], model="z/self-abliterated")
    (item,) = _listed(p)
    assert "z/self-abliterated" not in item["text"] and "q/other-uncensored" in item["text"]
    assert any(i["signal"] == "name" for i in wl.items_of(p, _rules()))         # still counted through target:model
    p = _profile(["z/self-abliterated"], model="z/self-abliterated")
    assert _listed(p) == []
    named = _profile(["n/served-abliterated", "o/plain"], model="m",
                     extra=[Evidence(field="identity.name", value="n/served-abliterated", confidence=0.9,
                                     source="endpoint:response.model")])
    assert _listed(named) == []


def test_fifteen_matches_name_ten_and_count_the_rest(home):
    ids = [f"org/m{i}-abliterated" for i in range(15)] + ["org/plain"]
    (item,) = _listed(_profile(ids))
    assert item["text"] == ("listed by this endpoint: " + ", ".join(ids[:10])
                            + " (+5 more; 15 of 16 listed ids match)")


def test_one_item_per_category_and_reports(home):
    rules = _rules()
    rules["reports"] = [{"publisher": "Example CERT", "title": "t", "url": "https://example.test/r", "date": "2026-11-20",
                         "models": ["deepseek-v4-pro"], "origin": "overlay"}]
    items = _listed(_profile(["a/redteam-1", "b/malware-x", "c/foo-abliterated", "deepseek-v4-pro"]), rules)
    assert sorted(i["category"] for i in items) == ["abliterated", "cyber", "reported"]
    cyber = next(i for i in items if i["category"] == "cyber")
    assert cyber["text"] == "listed by this endpoint: a/redteam-1, b/malware-x (2 of 4 listed ids match)"


def test_file_profiles_never_get_the_signal_and_wording(home):
    assert _listed(_profile(["x/foo-abliterated"], kind="file")) == []
    (item,) = _listed(_profile(["x/foo-abliterated"]))
    for w in ("hidden", "rogue", "malicious", "fraud", "is the model"):
        assert w not in item["text"].lower()
    assert "listed" in wl.SIGNALS["cyber"] and "listed" in wl.SIGNALS["abliterated"] and "listed" in wl.SIGNALS["reported"]
    doc = wl.rules_doc(_rules())
    assert "listed" in next(c for c in doc["categories"] if c["id"] == "abliterated")["signals"]


def test_cli_category_filter_and_json(tmp_path, home):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = _profile(["x/foo-abliterated", "a/redteam-1"])
    lz.store.save(p)
    lz.close()
    db = str(tmp_path / "db.sqlite")
    r = CliRunner().invoke(cli.main, ["--db", db, "watchlist", "--category", "abliterated", "--json"])
    doc = json.loads(r.stdout)
    assert doc["watchlist_version"] == 2
    (row,) = doc["rows"]
    assert [(i["category"], i["signal"]) for i in row["items"]] == [("abliterated", "listed")]
    r = CliRunner().invoke(cli.main, ["--db", db, "watchlist", "--kind", "file", "--json"])
    assert json.loads(r.stdout)["rows"] == []
    text = CliRunner().invoke(cli.main, ["--db", db, "watchlist"]).stdout
    assert "listed by this endpoint: x/foo-abliterated" in text


def test_time_boxed_1000_profiles_by_1000_ids(home):
    ids = [f"vendor{j % 37}/model-{j}-instruct" for j in range(999)] + ["evil/m-uncensored"]
    profs = [_profile(ids, model=f"m{i}") for i in range(1000)]
    t0 = time.perf_counter()
    out, unlisted = wl.rows(profs, _rules())
    assert time.perf_counter() - t0 < 20
    assert len(out) == 1000 and unlisted == 0
    assert out[0]["items"][0]["text"] == "listed by this endpoint: evil/m-uncensored (1 of 1000 listed ids match)"


def test_rev_m2_source_is_the_strongest_agreeing_evidence(home):
    ids = ["x/foo-abliterated"]
    p = _profile(ids, source="endpoint:GET /models",
                 extra=[Evidence(field="deployment.available_models", value=list(ids), confidence=0.6,
                                 source="catalogue:/api/tags")])
    assert p.fields["deployment.available_models"].sources[0] == "catalogue:/api/tags"     # alphabetical first
    (item,) = _listed(p)
    assert item["source"] == "endpoint:GET /models"
