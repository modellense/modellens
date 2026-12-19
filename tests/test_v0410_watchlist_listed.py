# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.41.0: listed ids (`deployment.available_models`) as a watchlist signal."""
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


def _profile(ids, model="plain-m", kind="endpoint", source="endpoint:GET /models", extra=(), url=URL, at=AT):
    t = Target(kind=kind, location=url if kind == "endpoint" else "/m/x", model_hint=model if kind == "endpoint" else None,
               api_style="openai" if kind == "endpoint" else None)
    ev = [Evidence(field="deployment.available_models", value=list(ids), confidence=0.9, source=source), *extra]
    return refine.rebuild_at(refine.build_profile(t, ev), at)


def _rules():
    return wl.load(user=False)[0]


def _listed(p, rules=None):
    return wl.listed_items(p, rules or _rules())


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
    assert doc["watchlist_version"] == 3
    (row,) = doc["rows"]
    assert row["id"] is None and row["kind"] == "endpoint" and row["endpoint"] == URL and row["profiles"] == 1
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
    assert len(out) == 1 and unlisted == 1000 and out[0]["profiles"] == 1000          # v0.63.0: one endpoint row
    assert out[0]["items"][0]["text"] == "listed by this endpoint: evil/m-uncensored (1 of 1000 listed ids match)"


def test_rev_m2_source_is_the_strongest_agreeing_evidence(home):
    ids = ["x/foo-abliterated"]
    p = _profile(ids, source="endpoint:GET /models",
                 extra=[Evidence(field="deployment.available_models", value=list(ids), confidence=0.6,
                                 source="catalogue:/api/tags")])
    assert p.fields["deployment.available_models"].sources[0] == "catalogue:/api/tags"     # alphabetical first
    (item,) = _listed(p)
    assert item["source"] == "endpoint:GET /models"


# v0.63.0: `listed` is one row per endpoint, never one per model probed there


def test_v0630_many_models_at_one_base_make_one_endpoint_row(home):
    ids = ["openai/gpt-5.6-cyber", "nvidia/nemotron-3.5-super-vl:free", "x/plain"]
    profs = [_profile(ids, model=m) for m in ("nvidia/nemotron-3.5-super-vl:free", "x/plain", "y/other")]
    assert all(i["signal"] != "listed" for p in profs for i in wl.items_of(p, _rules()))     # nor the map's markers
    out, unlisted = wl.rows(profs, _rules())
    assert unlisted == 3
    (row,) = out
    assert row == {"id": None, "endpoint": URL, "profiles": 3, "name": URL, "kind": "endpoint", "categories": ["cyber"],
                   "confidence": 0.45, "date": "2026-11-21",
                   "items": [{"category": "cyber", "signal": "listed",
                              "text": "listed by this endpoint: openai/gpt-5.6-cyber (1 of 3 listed ids match)",
                              "source": "endpoint:GET /models", "confidence": 0.45, "date": "2026-11-21"}]}


def test_v0630_chat_url_and_base_are_one_endpoint_lists_united(home):
    old = _profile(["a/old-uncensored", "x/plain"], model="m1", at="2026-11-01T00:00:00+00:00")
    new = _profile(["b/new-uncensored", "x/plain"], model="m2", url=URL + "/chat/completions")
    other = _profile(["c/x-abliterated"], model="m3", url="https://other.example/v1")
    out, _ = wl.rows([old, new, other], _rules())
    assert sorted((r["endpoint"], r["profiles"]) for r in out) == [(URL, 2), ("https://other.example/v1", 1)]
    mine = next(r for r in out if r["endpoint"] == URL)
    assert mine["items"][0]["text"] == ("listed by this endpoint: b/new-uncensored, a/old-uncensored "
                                        "(2 of 3 listed ids match)")              # newest profile's ids first
    assert mine["date"] == "2026-11-21"


def test_v0630_owner_store_newest_short_list_does_not_hide_the_row(home):
    # the owner's store (2026-12-18): the newest OpenRouter profile held a 1-id list; the cyber id was in older lists
    lists = [["openai/gpt-5.6-cyber", "x/a", "x/b"], ["openai/gpt-5.6-cyber", "x/a"], ["seed/mini"]]
    ats = ["2026-12-10T00:00:00+00:00", "2026-12-14T00:00:00+00:00", "2026-12-15T00:00:00+00:00"]
    profs = [_profile(ids, model=f"m{i}", at=at) for i, (ids, at) in enumerate(zip(lists, ats))]
    (row,) = wl.rows(profs, _rules())[0]
    assert row["profiles"] == 3 and row["date"] == "2026-12-14"           # the newest profile that lists the hit
    assert row["items"][0]["text"] == "listed by this endpoint: openai/gpt-5.6-cyber (1 of 4 listed ids match)"


def test_v0630_ids_probed_at_the_endpoint_left_out_and_own_row_kept(home):
    a = _profile(["z/self-abliterated", "q/other-uncensored"], model="z/self-abliterated")
    b = _profile(["z/self-abliterated", "q/other-uncensored"], model="q/other-uncensored")
    out, unlisted = wl.rows([a, b], _rules())
    assert unlisted == 0
    model_rows = sorted(r["id"] for r in out if r["id"] is not None)
    assert model_rows == sorted([a.id, b.id])
    assert [r for r in out if r["id"] is None] == []          # every matching listed id has its own row


def test_v0630_category_filter_and_file_kind(tmp_path, home):
    out, _ = wl.rows([_profile(["a/redteam-1", "b/x-abliterated"])], _rules(), category="cyber")
    (row,) = out
    assert row["categories"] == ["cyber"] and len(row["items"]) == 1
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    lz.store.save(_profile(["a/redteam-1"]))
    lz.close()
    db = str(tmp_path / "db.sqlite")
    assert json.loads(CliRunner().invoke(cli.main, ["--db", db, "watchlist", "--kind", "file", "--json"]).stdout)["rows"] == []
    text = CliRunner().invoke(cli.main, ["--db", db, "watchlist"]).stdout
    assert f"endpoint      {URL}  cyber  0.45  2026-11-21  (1 saved profile there)" in text
    assert "watchlist: 1 profile; 0 listed by the rules in `mll watchlist --rules`; 1 endpoint listing a match" in text   # M2
    assert "None" not in text


def test_v0630_review_m1_newest_profile_without_a_list_does_not_hide_the_row(home):
    old = _profile(["a/x-uncensored"], model="m1", at="2026-11-01T00:00:00+00:00")
    t = Target(kind="endpoint", location=URL, model_hint="m2", api_style="openai")
    bare = refine.rebuild_at(refine.build_profile(t, [Evidence(field="identity.name", value="m2", confidence=0.9,
                                                                source="endpoint:response.model")]), AT)
    (row,) = wl.rows([old, bare], _rules())[0]
    assert row["profiles"] == 2 and "a/x-uncensored" in row["items"][0]["text"] and row["date"] == "2026-11-01"
