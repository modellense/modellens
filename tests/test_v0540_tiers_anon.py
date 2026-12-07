# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0 (2026-12-08): tiers.yaml `access: anonymous` (documented use without a key
or account, rate limited) and `models_tagged: "<suffix>"` (models whose id ends with the tag; no offers, matches saved
profiles only). Rows for OVH AI Endpoints and the Kilo gateway (`:free`) from the pages read on 2026-12-08. No network."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import chatcheck, cli, plugin_api, special
from modellens.free import tiers as ftiers
from modellens.free import views as fviews
from modellens.refine import build_profile
from modellens.schemas import Target
from modellens.service import ModelLens

KILO = "https://ai-gateway.kilo.ai/api/v1"
OVH = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    monkeypatch.delenv("MODELLENS_FREE_TIERS_FILE", raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    yield tmp_path / "home"


@pytest.fixture
def lens(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lz
    lz.close()


def doc(**row):
    base = {"provider": "groq", "models": ["m-1"], "limits": "synthetic", "url": "https://example.test/x",
            "read": "2026-12-08"}
    base.update(row)
    return {"tiers": [{k: v for k, v in base.items() if v is not None}]}


def prof(location, model, style="openai"):
    return build_profile(Target(kind="endpoint", location=location, model_hint=model, api_style=style), [])


# ---------------------------------------------------------------- reader
@pytest.mark.parametrize("row,msg", [
    ({"access": "public"}, "access must be `anonymous`"),
    ({"access": True}, "access must be `anonymous`"),
    ({"access": "anonymous", "needs_key": True}, "access: anonymous and needs_key"),
    ({"free": False}, "free: false only with access: anonymous"),
    ({"free": "no", "access": "anonymous"}, "free must be true or false"),
    ({"models_tagged": ":free"}, "exactly one of models and models_tagged"),
    ({"models": None}, "exactly one of models and models_tagged"),
    ({"models": None, "models_tagged": "free"}, "models_tagged must be"),
    ({"models": None, "models_tagged": ":"}, "models_tagged must be"),
    ({"models": None, "models_tagged": ":FREE"}, "models_tagged must be"),
    ({"models": None, "models_tagged": ":" + "a" * 16}, "models_tagged must be"),
    ({"models": None, "models_tagged": ["::free"]}, "models_tagged must be"),
])
def test_reader_refuses(row, msg):
    with pytest.raises(ftiers.TiersFileError, match=msg):
        ftiers.rows(doc(**row))


def test_reader_accepts_and_tagged_rows_make_no_offers():
    d = {"tiers": doc(access="anonymous", free=False)["tiers"]
         + doc(models=None, models_tagged=":free-1", access="anonymous", provider="kilo-gateway")["tiers"]}
    offers = ftiers.rows(d)
    assert [o["model"] for o in offers] == ["m-1"]
    assert offers[0]["facts"]["access"] == "anonymous" and offers[0]["facts"]["free"] is False
    assert ftiers.is_anonymous(offers[0]) and not ftiers.is_free(offers[0])
    assert ftiers.tagged(d) == [{"provider": "kilo-gateway", "tag": ":free-1", "access": "anonymous", "free": True,
                                 "needs_key": False, "limits": "synthetic", "url": "https://example.test/x",
                                 "read": "2026-12-08"}]
    plain = ftiers.rows(doc())[0]
    assert "access" not in plain["facts"] and "free" not in plain["facts"] and ftiers.is_free(plain)


def test_shipped_ovh_and_kilo_rows():
    offers = ftiers.load()
    ovh = [o for o in offers if o["provider"] == "ovhcloud"]
    assert len(ovh) == 1 and ovh[0]["model"] == "all"
    f = ovh[0]["facts"]
    assert f["access"] == "anonymous" and f["free"] is False and f["read"] == "2026-12-08" and f["needs_key"] is False
    assert f["url"] == "https://docs.ovhcloud.com/en/guides/public-cloud/ai-machine-learning/ai-endpoints-getting-started"
    assert "2 requests per minute per IP and per model" in ovh[0]["limits"]["text"]
    assert "does not use the word free" in ovh[0]["note"]
    assert not [o for o in offers if o["provider"] == "kilo-gateway"]        # a tagged row: no offers
    kilo = [t for t in ftiers.load_tagged() if t["provider"] == "kilo-gateway"]
    assert len(kilo) == 1 and kilo[0]["tag"] == ":free" and kilo[0]["access"] == "anonymous" and kilo[0]["free"]
    assert kilo[0]["url"] == "https://kilo.ai/docs/gateway/usage-and-billing" and kilo[0]["read"] == "2026-12-08"
    assert "200 requests per hour" in kilo[0]["limits"]


# ---------------------------------------------------------------- special categories
def cats(p):
    return {c["id"]: c for c in plugin_api.special_categories(p)}


def test_special_kilo_free_is_free_and_anonymous_ovh_is_anonymous_only(home):
    k = cats(prof(KILO, "x/y:free"))
    assert k["free"] == {"id": "free", "label": "Free", "reason": special.FREE_PAGE, "source": "tiers"}
    assert k["nokey_chat"]["label"] == "Anonymous" and k["nokey_chat"]["source"] == "tiers"
    assert k["nokey_chat"]["reason"] == ("usable with no key or other authorization, per the provider's guide (limits: free "
                                         "models per IP: 200 requests per hour, anonymous and authenticated)")
    assert cats(prof(KILO, "x/y")) == {}                     # not tagged
    assert cats(prof(KILO, ":free")) == {}                   # the tag alone is no model id
    o = cats(prof(OVH, "Meta-Llama-3_3-70B-Instruct"))
    assert list(o) == ["nokey_chat"]                         # never free
    assert o["nokey_chat"]["reason"] == ("usable with no key or other authorization, per the provider's guide (limits: 2 "
                                         "requests per minute per IP and per model)")
    assert not (home / "free.sqlite").exists()


def test_measured_refusal_outranks_documented(home):
    from modellens.schemas import Evidence
    p = build_profile(Target(kind="endpoint", location=OVH, model_hint="m", api_style="openai"),
                      [Evidence(field="deployment.keyless_chat", value={"outcome": "refused", "status": 401,
                                                                        "at": "2026-12-08T10:00:00Z"},
                                confidence=0.9, source="keyless:chat")])
    assert cats(p) == {}
    assert special.show_lines(p) == ["  anonymous: no (needs a key; checked 2026-12-08)"]
    q = build_profile(Target(kind="endpoint", location=KILO, model_hint="a:free", api_style="openai"), [])
    assert special.show_lines(q) == [f"  free: yes ({special.FREE_PAGE})",
                                     "  anonymous: yes (per the provider's guide (limits: free models per IP: 200 "
                                     "requests per hour, anonymous and authenticated))"]


def test_ovh_offer_never_links_as_free(home, lens):
    lens.free_update("tiers", chat_check=False)
    q = lens._upsert(Target(kind="endpoint", location=OVH, model_hint="m-x", api_style="openai"), [])
    assert q.get("deployment.free_offer") is None
    assert "free" not in cats(q) and "nokey_chat" in cats(q)
    out = CliRunner().invoke(cli.main, ["show", q.id], obj=lens, catch_exceptions=False).output
    assert "  anonymous: yes (per the provider's guide" in out and "free: yes" not in out


# ---------------------------------------------------------------- free list
def test_free_list_json_and_text(home, lens):
    lens.free_update("tiers", chat_check=False)
    lens._upsert(Target(kind="endpoint", location=KILO, model_hint="x/y:free", api_style="openai"), [])
    lens._upsert(Target(kind="endpoint", location=OVH, model_hint="m-x", api_style="openai"), [])
    r = CliRunner().invoke(cli.main, ["free", "list", "--json"], obj=lens, catch_exceptions=False)
    d = json.loads(r.output)
    assert {o["provider"] for o in d["offers"]} == {"gemini"} and all(o["anonymous"] is None for o in d["offers"])
    assert [(u["provider"], u["model"], u["anonymous"]) for u in d["anonymous"]] == [("ovhcloud", "all", "documented")]
    assert [s["name"] for s in d["anonymous"][0]["saved"]] == ["m-x"]
    assert len(d["saved"]) == 1
    s = d["saved"][0]
    assert s["model"] == "x/y:free" and s["anonymous"] == "documented" and s["reason"] == special.FREE_PAGE
    assert s["source"] == "tiers"
    text = CliRunner().invoke(cli.main, ["free", "list"], obj=lens, catch_exceptions=False).output
    lines = text.splitlines()
    assert lines[0] == "Free models:" and "Anonymous models:" in lines
    un = lines[lines.index("Anonymous models:") + 1]
    assert "[tiers] ovhcloud, anonymous (documented)" in un
    assert not any("ovhcloud" in ln for ln in lines[:lines.index("Anonymous models:")])
    assert fviews.list_doc(source="tiers")["anonymous"][0]["provider"] == "ovhcloud"


# ---------------------------------------------------------------- anonymous check targets
def test_chat_check_targets():
    anon = {"source": "tiers", "model": "m-1", "endpoint": "ovhcloud", "facts": {"access": "anonymous",
                                                                                 "needs_key": False}}
    assert chatcheck.offer_style(anon) == "openai"                       # checked: anonymous by documentation
    assert chatcheck.offer_style({**anon, "model": "all"}) == chatcheck.NOT_CHECKED          # m1 holds
    assert chatcheck.offer_style({**anon, "facts": {"needs_key": True}}) == chatcheck.NOT_CHECKED
