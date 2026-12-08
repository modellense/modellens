# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.27.0: claims, routing and providers (M1-M6).

Every test is offline: replies come from `scripts/test_server.py`'s router-* and fleet-store modes in process
(`route_capture.stub`). A5 compares with goldens captured from the untouched v0.26.2 code; A8 opens a DB written by
tag v0.26.2's code (`tests/fixtures/db-v0.26.2.sqlite`).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

import stub_harness as rc
from modellens import cli, routing, shell
from modellens import service_probes as sp
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.store import Store
from root_paths_off import _pre_0560_root_paths  # noqa: F401,E402  (recorded exception v0.56.0)

ROOT = Path(__file__).resolve().parents[1]
KEY = "sk-route-pref-test-0123456789abcdef"
TS = rc.test_server()
RM = TS.ROUTER_MODEL
BASE = rc.BASE


def lens(tmp_path, name="db"):
    return ModelLens(tmp_path / f"{name}.sqlite", tmp_path / "out")


def probe(lz, mode, *, log=None, intensity=3, model=RM, base=BASE, transport=None, **kw):
    return lz.probe(base, model, "openai", api_key=KEY, guardrails=False,
                    transport=transport or rc.stub(mode, log), intensity=intensity, **kw)


def chat_bodies(log):
    return [b for m, u, b in log if m == "POST" and isinstance(b, dict) and "messages" in b]


def gets(log):
    return [u.split("http://testserver", 1)[-1] for m, u, b in log if m == "GET"]


def findings(p):
    return [f for f in (p.get("deployment.listing_findings") or []) if str(f).startswith("routing:")]


# ================================================================ A1: a pin honoured, stored and reused by drift

KEY_C3 = "sk-test-v0340"    # v0.34.0: a remote host drifted with no key is listing only


def test_a1_pin_honoured_stored_and_reused_by_drift(tmp_path):
    lz = lens(tmp_path)
    log = []
    p, d = probe(lz, "router-acme", log=log, route_pref=["only=Acme"])
    assert p.get("deployment.served_by") == "Acme"
    assert findings(p) == []
    used = p.get("deployment.route_pref_used")
    assert used["provider"] == {"only": ["Acme"]} and used.get("preset") is None
    bodies = chat_bodies(log)
    assert bodies and all(b.get("provider") == {"only": ["Acme"]} for b in bodies)
    # never on route probes, GETs or anything without messages
    assert all("provider" not in b for m, u, b in log if isinstance(b, dict) and "messages" not in b)
    assert sum(1 for g in gets(log) if g.startswith("/v1/generation?id=gen-")) == 1
    log2 = []
    r = lz.drift(p.id, transport=rc.stub("router-acme", log2), api_key=KEY_C3)
    assert chat_bodies(log2) and all(b.get("provider") == {"only": ["Acme"]} for b in chat_bodies(log2))
    assert sum(1 for g in gets(log2) if g.startswith("/v1/generation")) == 1
    assert not any(g.startswith(("/v1/endpoints/zdr", "/v1/providers")) for g in gets(log2))     # M1
    q = lz.get(p.id)
    assert q.get("deployment.served_by") == "Acme" and q.get("deployment.route_pref_used") == used
    assert "route preference changed" not in " ".join(r.notes)
    lz.close()


def test_a1_drift_with_another_preference_is_not_compared(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-acme", route_pref=["only=Acme"])
    r = lz.drift(p.id, transport=rc.stub("router-acme"), route_pref=["none"], api_key=KEY_C3)
    assert any("route preference changed" in n for n in r.notes)
    assert {"served id", "service"} <= set(r.not_compared)
    assert lz.get(p.id).get("deployment.route_pref_used") is None
    lz.close()


def test_a1_no_preference_no_generation_lookup_and_no_provider_key(tmp_path):
    lz = lens(tmp_path)
    log = []
    p, _ = probe(lz, "router-acme", log=log)
    assert not any(g.startswith("/v1/generation") for g in gets(log))
    assert all("provider" not in b for m, u, b in log if isinstance(b, dict))
    assert p.get("deployment.served_by") is None and p.get("deployment.route_pref_used") is None
    lz.close()


def test_a1_generation_404_is_not_reported_without_retry(tmp_path):
    lz = lens(tmp_path)
    log = []
    p, d = probe(lz, "router-gen404", log=log, route_pref=["only=Acme"])
    assert sum(1 for g in gets(log) if g.startswith("/v1/generation")) == 1
    assert p.get("deployment.served_by") is None and d["generation"] == "not reported"
    lz.close()


# ================================================================ A2, A3: findings

def test_a2_pin_ignored_gives_the_finding(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-other", route_pref=["only=Acme"])
    assert p.get("deployment.served_by") == "Other"
    assert findings(p) == ["routing: pinned Acme but served by Other"]
    lz.close()


def test_a2_order_with_fallbacks_off_is_a_pin(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-other", route_pref=["order=Acme,Zeta", "allow_fallbacks=false"])
    assert "routing: pinned Acme but served by Other" in findings(p)
    lz.close()


def test_a2_hostile_provider_name_is_dropped_with_a_finding(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-hostile", route_pref=["only=Acme"])
    assert p.get("deployment.served_by") is None
    lf = p.get("deployment.listing_findings") or []
    assert any("dropped" in str(f) and "provider name" in str(f) for f in lf)
    assert not any("\x1b" in json.dumps(e.value) for e in p.evidence if isinstance(e.value, str))
    lz.close()


def test_a3_silent_fallback(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-fallback", route_pref=["only=Acme", "allow_fallbacks=false"])
    assert p.get("deployment.served_by") == "Acme"
    assert findings(p) == ["routing: fallbacks off but another provider seen (Other)"]
    lz.close()


def test_a3_zdr_asked_but_served_by_not_listed(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-other", route_pref=["zdr=true"])
    assert "routing: ZDR asked for but Other is not listed as a ZDR endpoint for this model" in findings(p)
    lz.close()


def test_a3_findings_unit():
    pref = {"only": ["Acme"], "allow_fallbacks": False}
    out = routing.findings(pref, "acme", ["Zeta"], None)
    assert out == ["routing: fallbacks off but another provider seen (Zeta)"]          # names compared normalised
    assert routing.findings({"zdr": True}, "Acme", [], {"zdr_endpoints": [{"provider": "Acme"}]}) == []


# ================================================================ A4: data policy

def test_a4_data_policy_read_and_kept_below_measurement(tmp_path):
    lz = lens(tmp_path)
    log = []
    p, d = probe(lz, "router-acme", log=log)
    dp = p.get("deployment.data_policy")
    assert dp["zdr_endpoints"] == [{"provider": "Acme", "safety_retention": False}]
    assert dp["providers"]["Acme"] == {"privacy_policy_url": True, "headquarters": "US", "datacenters": ["US", "DE"]}
    assert dp["providers"]["Other"]["privacy_policy_url"] is False
    assert "Zeta" not in dp["providers"]                                   # not serving this model: not stored
    assert dp["endpoints"] == [{"provider": "Acme", "quantization": "fp8", "status": "0"},
                               {"provider": "Other", "quantization": "bf16", "status": "0"}]
    ev = [e for e in p.evidence if e.field == "deployment.data_policy"]
    assert ev and all(e.source == "listing:openrouter" and e.confidence <= 0.6 for e in ev)
    g = gets(log)
    assert "/v1/endpoints/zdr" in g and "/v1/providers" in g and "/v1/models/acme/widget-7b/endpoints" in g
    lz.close()


def test_a4_hostile_values_dropped_with_findings(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-hostile")
    dp = p.get("deployment.data_policy")
    names = [z["provider"] for z in dp["zdr_endpoints"]]
    assert names == ["Acme"]
    assert "headquarters" not in dp["providers"]["Acme"]
    assert all(len(json.dumps(v)) < 2000 for v in dp.values())
    lf = " ".join(map(str, p.get("deployment.listing_findings") or []))
    assert "dropped" in lf and "provider name" in lf and "headquarters" in lf
    lz.close()


def test_a4_data_policy_not_sent_below_intensity_3_or_on_other_shapes(tmp_path):
    lz = lens(tmp_path)
    log = []
    probe(lz, "router-acme", log=log, intensity=2)
    log2 = []
    probe(lz, None, log=log2, intensity=3, model=rc.MODEL)
    for g in gets(log) + gets(log2):
        assert not g.startswith(("/v1/endpoints/zdr", "/v1/providers", "/v1/generation"))
        assert not g.endswith("/endpoints")
    lz.close()


def test_a4_model_endpoints_path_validation():
    ok = sp.build_url("https://h.example/api/v1", "openai", "/models/{author}/{slug}/endpoints", "acme/w-7b:free")
    assert ok == "https://h.example/api/v1/models/acme/w-7b%3Afree/endpoints"
    for bad in ("acme", "a/b/c", "../x", "a/..", "./b", "a%2Fb/c", "a/b%2F", "", "a /b", "a/" + "x" * 97):
        with pytest.raises(ValueError):
            sp.build_url("https://h.example/api/v1", "openai", "/models/{author}/{slug}/endpoints", bad)


def test_a4_validator_when_listing_shape():
    doc = {"version": 1, "probes": [{"id": "x", "method": "GET", "path": "/providers", "cost": "free", "rarity": 3,
                                     "when": {"listing_shape": "hf-router"}}], "matches": []}
    with pytest.raises(sp.SignatureFileError):
        sp.validate(doc)
    doc["probes"][0]["when"] = {"listing_shape": "openrouter"}
    assert sp.validate(doc).probes[0].when == {"listing_shape": "openrouter"}


def test_a4_data_policy_probes_never_in_service_selection():
    spec = sp.load()
    ids = {p.id for p in sp.select(spec, 9, "openai", [])}
    assert not ids & {"zdr_list", "providers_list", "model_endpoints"}
    dp = {p.id for p in sp.data_policy_probes(spec, 3, "openai")}
    assert dp == {"zdr_list", "providers_list", "model_endpoints"}
    assert sp.data_policy_probes(spec, 2, "openai") == [] and sp.data_policy_probes(spec, 9, "anthropic") == []
    assert all(p.method == "GET" and p.cost == "free" for p in spec.probes if p.id in dp)


# ================================================================ A5: no preference means unchanged output



def test_a5_plan_bounds_and_plan_only_document(tmp_path, monkeypatch):
    st = {s.name: (s.requests_min, s.requests_max) for s in ep.probe_stages(False, "openai", 4,
                                                                            data_policy=3, generation=True)}
    assert st["data policy"] == (0, 3) and st["generation"] == (0, 1)
    st0 = [s.name for s in ep.probe_stages(False, "openai", 0)]
    assert "data policy" not in st0 and "generation" not in st0
    dr = [s.name for s in ep.drift_stages("openai", 0, generation=True)]
    assert "generation" in dr and "data policy" not in dr
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "c.db"), "probe", BASE, "--model", RM, "--intensity", "3",
                                      "--route-pref", "only=Acme", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    t = doc["targets"][0]
    assert t["route_pref"] == {"only": ["Acme"]}
    names = {s["name"]: (s["requests_min"], s["requests_max"]) for s in t["stages"]}
    assert names["data policy"] == (0, 3) and names["generation"] == (0, 1)


# ================================================================ --route-pref parsing (usage errors, exit 2)

@pytest.mark.parametrize("vals", [["colour=red"], ["only=Ac/me"], ["only=" + ",".join(f"p{i}" for i in range(17))],
                                  ["zdr=yes"], ["data_collection=maybe"], ["only="], ["only"], ["pin:"],
                                  ["strict-privacy", "pin:acme"], ["strict-privacy", "zdr=false"]])
def test_route_pref_usage_errors(vals):
    with pytest.raises(routing.RoutePrefError):
        routing.parse(vals)


def test_route_pref_parse_ok():
    r = routing.parse(["order=Acme, Zeta", "allow_fallbacks=false", "data_collection=deny"])
    assert r.keys == {"order": ["Acme", "Zeta"], "allow_fallbacks": False, "data_collection": "deny"}
    assert routing.parse(["none"]).clear is True
    assert routing.parse(["strict-privacy"]).preset == "strict-privacy"


def test_route_pref_refused_on_anthropic_style_before_any_request(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "c.db"), "probe", "http://testserver", "--style",
                                      "anthropic", "--route-pref", "only=Acme"], env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2 and not calls


def test_route_pref_cli_usage_error_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "c.db"), "probe", BASE, "--route-pref", "bogus=1"],
                           env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2 and not calls


# ================================================================ A9: presets

def test_a9_strict_privacy_refused_without_a_listed_zdr_endpoint(tmp_path):
    lz = lens(tmp_path)
    probe(lz, "router-nozdr")                    # stored data policy: no ZDR endpoint for the model
    log = []
    with pytest.raises(routing.RoutePrefError, match="no ZDR endpoint"):
        probe(lz, "router-nozdr", log=log, route_pref=["strict-privacy"])
    assert log == []
    lz.close()


def test_a9_strict_privacy_expands(tmp_path):
    lz = lens(tmp_path)
    probe(lz, "router-acme")
    log = []
    p, _ = probe(lz, "router-acme", log=log, route_pref=["strict-privacy"])
    want = {"zdr": True, "data_collection": "deny", "allow_fallbacks": False}
    assert p.get("deployment.route_pref_used") == {"provider": want, "preset": "strict-privacy"}
    assert all(b["provider"] == want for b in chat_bodies(log))
    lz.close()


def test_a9_pin_resolves_and_did_you_mean(tmp_path):
    lz = lens(tmp_path)
    probe(lz, "router-acme")
    p, _ = probe(lz, "router-acme", route_pref=["pin:acme"])
    assert p.get("deployment.route_pref_used") == {"provider": {"only": ["Acme"], "allow_fallbacks": False},
                                                  "preset": "pin:Acme"}
    log = []
    with pytest.raises(routing.RoutePrefError, match="did you mean Acme"):
        probe(lz, "router-acme", log=log, route_pref=["pin:acmee"])
    assert log == []
    lz.close()


def test_a9_pin_without_listed_providers_is_refused(tmp_path):
    lz = lens(tmp_path)
    with pytest.raises(routing.RoutePrefError):
        probe(lz, "router-acme", route_pref=["pin:acme"])
    lz.close()


def test_a9_pin_of_a_provider_that_no_longer_serves(tmp_path):
    lz = lens(tmp_path)
    probe(lz, "router-fallback")
    with pytest.raises(routing.RoutePrefError, match="no longer serves"):
        probe(lz, "router-fallback", route_pref=["pin:zeta"])      # a ZDR entry, but not among its endpoints
    lz.close()


def test_a9_same_as_last(tmp_path):
    lz = lens(tmp_path)
    with pytest.raises(routing.RoutePrefError, match="served_by"):
        probe(lz, "router-acme", route_pref=["same-as-last"])
    probe(lz, "router-other", route_pref=["only=Other"])
    log = []
    p, _ = probe(lz, "router-other", log=log, route_pref=["same-as-last"])
    assert all(b["provider"] == {"only": ["Other"], "allow_fallbacks": False} for b in chat_bodies(log))
    assert p.get("deployment.route_pref_used")["preset"] == "same-as-last"
    lz.close()


def test_a9_cli_exit_2_with_did_you_mean(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    probe(lz, "router-acme")
    lz.close()
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a))
    r = CliRunner().invoke(cli.main, ["--db", str(db), "probe", BASE, "--model", RM, "--route-pref", "pin:acmee"],
                           env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2 and "did you mean Acme" in r.output and not calls


# ================================================================ A10: route suggest

def test_a10_route_suggest_on_stored_data_sends_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    p, _ = probe(lz, "router-acme", route_pref=["only=Acme"])
    lz.close()
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a))
    r = CliRunner().invoke(cli.main, ["--db", str(db), "route", "suggest", p.id, "--json"],
                           env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    rows = {x["provider"]: x for x in doc["providers"]}
    assert rows["Acme"]["zdr"] is True and rows["Acme"]["served_last"] is True
    assert rows["Acme"]["quantization"] == "fp8" and rows["Other"]["zdr"] is False
    assert rows["Acme"]["command"].endswith("--route-pref pin:Acme")
    assert any(s["command"].endswith("--route-pref strict-privacy") for s in doc["suggestions"])
    assert not calls
    r = CliRunner().invoke(cli.main, ["--db", str(db), "route", "suggest", p.id[:6]])        # prefix, plain text
    assert r.exit_code == 0 and "--route-pref pin:Acme" in r.stdout and not calls


def test_a10_route_suggest_refresh_sends_at_most_3_free_gets(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    p, _ = probe(lz, "router-acme")
    lz.close()
    log = []
    inner = rc.stub("router-nozdr", log)
    seen = []

    def t(method, url, headers, body):
        seen.append(method)
        return inner(method, url, headers, body)
    monkeypatch.setattr(ep, "requests_transport", t)
    r = CliRunner().invoke(cli.main, ["--db", str(db), "route", "suggest", p.id, "--refresh", "--json"],
                           env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert 1 <= len(seen) <= 3 and set(seen) == {"GET"}
    st = Store(db)
    assert st.get(p.id).get("deployment.data_policy").get("zdr_endpoints") in (None, [])
    st.close()
    r = CliRunner().invoke(cli.main, ["--db", str(db), "route", "suggest", p.id, "--refresh", "--plan-only",
                                      "--json"], env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    names = {s["name"]: (s["requests_min"], s["requests_max"]) for s in json.loads(r.stdout)["targets"][0]["stages"]}
    assert names == {"data policy": (0, 3)}
    assert len(seen) <= 3


def test_a10_refresh_never_follows_a_redirect(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    p, _ = probe(lz, "router-acme")
    lz.close()
    seen = []

    def t(method, url, headers, body):
        seen.append(url)
        return 307, {"location": BASE + "/elsewhere"}, None
    monkeypatch.setattr(ep, "requests_transport", t)
    CliRunner().invoke(cli.main, ["--db", str(db), "route", "suggest", p.id, "--refresh"],
                       env={"MODELLENS_API_KEY": KEY})
    assert len(seen) <= 3 and not any(u.endswith("/elsewhere") for u in seen)


@pytest.mark.parametrize("bad", ["acme/../x", "acme/w/x", "acme%2Fw", "../w"])
def test_a10_hostile_model_id_refused_before_any_request(tmp_path, monkeypatch, bad):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    p, _ = probe(lz, "router-acme", model=bad, intensity=0)
    lz.close()
    seen = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: seen.append(a))
    r = CliRunner().invoke(cli.main, ["--db", str(db), "route", "suggest", p.id, "--refresh"],
                           env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code != 0 and not seen and "model id" in r.output


# ================================================================ A6: provider links

def _links(db, pid):
    c = sqlite3.connect(db)
    try:
        return sorted(c.execute("SELECT p.name, p.kind, l.hop, l.source FROM provider_links l JOIN providers p ON "
                                "p.id = l.provider_id WHERE l.profile_id=?", (pid,)).fetchall())
    finally:
        c.close()


def test_a6_links_from_five_sources_and_replacement(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    (home / "endpoints.yaml").write_text("version: 1\nendpoints:\n  - name: stubrouter\n    base_url: "
                                         "'http://127.0.0.1:8/v1'\n    api_style: openai\n    auth: bearer\n"
                                         "    local: true\n    kind: router\n    docs: 'https://stub.example/docs'\n")
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    db = tmp_path / "db.sqlite"
    lz = ModelLens(db, tmp_path / "out")
    base = "http://127.0.0.1:8/v1"

    def fleet(method, url, headers, body):        # the stub over a base URL that names a known endpoint
        return rc.stub("router-acme")(method, url.replace("http://127.0.0.1:8", "http://testserver"), headers, body)
    p, _ = probe(lz, None, base=base, transport=fleet, route_pref=["only=Acme"])
    q, _ = probe(lz, "fleet-store")
    lz.provider_link("UserCo", p.id, hop=0)
    got = _links(db, p.id)
    assert ("stubrouter", "router", 0, "endpoints") in got
    assert ("Acme", "upstream", 0, "served_by") in got
    assert ("UserCo", "upstream", 0, "user") in got
    gq = _links(db, q.id)
    assert ("UpCloud", "upstream", 0, "listing") in gq
    # a re-run with the preference cleared: served_by goes with its evidence, the user link stays
    p2, _ = probe(lz, None, base=base, transport=fleet, route_pref=["none"])
    got2 = _links(db, p2.id)
    assert not any(s == "served_by" for *_, s in got2)
    assert ("UserCo", "upstream", 0, "user") in got2 and ("stubrouter", "router", 0, "endpoints") in got2
    # links are rebuilt on every save (a correction), user links untouched
    lz.correct(p2.id, {"identity.version": "9"})
    assert _links(db, p2.id) == got2
    # remove drops the links, keeps the providers
    lz.remove(p2.id)
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM provider_links WHERE profile_id=?", (p2.id,)).fetchone()[0] == 0
    assert c.execute("SELECT COUNT(*) FROM providers WHERE name='UserCo'").fetchone()[0] == 1
    c.close()
    lz.close()


def test_a6_link_is_exact_id_and_hop_not_null(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-acme", intensity=0)
    with pytest.raises(Exception):
        lz.provider_link("UserCo", p.id[:6])
    lz.provider_link("UserCo", p.id)
    lz.provider_link("UserCo", p.id)                     # no duplicate (hop 0, NOT NULL)
    c = sqlite3.connect(tmp_path / "db.sqlite")
    assert c.execute("SELECT COUNT(*) FROM provider_links WHERE source='user'").fetchone()[0] == 1
    assert c.execute("SELECT COUNT(*) FROM provider_links WHERE hop IS NULL").fetchone()[0] == 0
    c.close()
    lz.provider_unlink("UserCo", p.id)
    assert lz.provider_show("UserCo")["profiles"] == []
    lz.close()


def test_a6_rename_and_merge(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-acme", intensity=0)
    lz.provider_link("A", p.id)
    lz.provider_link("B", p.id)
    with pytest.raises(ValueError):
        lz.provider_rename("A", "b")                         # exists (case-insensitive): needs --merge
    lz.provider_rename("A", "B", merge=True)
    assert [x["name"] for x in lz.provider_list()["providers"]] == ["B"]
    lz.provider_rename("B", "C")
    assert lz.provider_show("C")["profiles"][0]["id"] == p.id
    lz.close()


def test_a6_orphan_links_ignored_and_counted(tmp_path):
    lz = lens(tmp_path)
    p, _ = probe(lz, "router-acme", intensity=0)
    lz.provider_link("UserCo", p.id)
    c = sqlite3.connect(tmp_path / "db.sqlite")
    c.execute("DELETE FROM profiles WHERE id=?", (p.id,))      # what a 0.26.x `remove` leaves behind
    c.commit()
    c.close()
    doc = lz.provider_list()
    assert doc["orphan_links"] == 1 and doc["providers"][0]["profiles"] == 0
    assert lz.provider_show("UserCo")["profiles"] == []
    lz.close()


def test_a6_cli_and_rest(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    p, _ = probe(lz, "router-acme", route_pref=["only=Acme"])
    lz.close()
    run = lambda *a: CliRunner().invoke(cli.main, ["--db", str(db), *a])  # noqa: E731
    assert run("provider", "link", "UserCo", p.id[:6]).exit_code != 0       # exact id only (M6)
    assert run("provider", "link", "UserCo", p.id, "--hop", "2").exit_code == 0
    r = run("provider", "list", "--json")
    assert {x["name"] for x in json.loads(r.stdout)["providers"]} >= {"Acme", "UserCo"}
    r = run("provider", "show", "acme")
    assert r.exit_code == 0 and "claim" in r.stdout and p.id in r.stdout
    r = run("provider", "show", "UserCo")
    assert "authoritative" in r.stdout
    from starlette.testclient import TestClient
    from modellens.api import create_app
    lz = ModelLens(db, tmp_path / "out")
    c = TestClient(create_app(lz))
    assert c.get("/providers").status_code == 200
    assert c.get("/providers/Acme").json()["name"] == "Acme"
    assert c.get("/providers/nope").status_code == 404
    lz.close()


def test_provider_and_route_have_shell_rows():
    assert "provider" in shell.CORE_TABLE and "route" in shell.CORE_TABLE
    assert shell.missing_rows(cli.main) == []


# ================================================================ A7: shared-backend hint

# A8 (a 0.26.2 DB opens, migrates, keeps every row) is in tests/test_db_compat.py


# ================================================================ plan-only writes nothing (new tables too)

def test_plan_only_with_route_pref_and_provider_rows_writes_nothing(tmp_path, monkeypatch):
    import hashlib
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    p, _ = probe(lz, "router-acme", route_pref=["only=Acme"])
    lz.provider_link("UserCo", p.id)
    lz.close()

    def state():
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return {t: hashlib.sha256(repr(sorted(map(tuple, c.execute(f"SELECT * FROM {t}")))).encode()).hexdigest()
                    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        finally:
            c.close()
    before = state()
    assert "provider_links" in before
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a))
    for args in (["probe", BASE, "--model", RM, "--route-pref", "pin:acme", "--intensity", "3"],
                 ["drift", p.id, "--route-pref", "none"],          # refine has no --route-pref since 2026-11-29
                 ["route", "suggest", p.id, "--refresh"], ["route", "suggest", p.id]):
        r = CliRunner().invoke(cli.main, ["--db", str(db), *args, "--plan-only"], env={"MODELLENS_API_KEY": KEY})
        assert r.exit_code == 0, (args, r.output)
    assert state() == before and not calls


def test_new_regexes_are_module_constants():
    """Lesson 46: every new regex over API text is a module constant, so tests/test_regex_sweep.py finds it."""
    assert isinstance(routing.NAME_RE.pattern, str) and isinstance(routing.GEN_ID_RE.pattern, str)
    assert isinstance(sp.MODEL_PATH_RE.pattern, str)
    assert sys.modules["modellens.routing"] is routing


# ================================================================: a re-probe reuses the stored choice

def test_q2_reprobe_reuses_the_stored_preference(tmp_path):
    lz = lens(tmp_path)
    probe(lz, "router-acme", route_pref=["only=Acme"])
    log = []
    p, d = probe(lz, "router-acme", log=log)
    assert chat_bodies(log) and all(b.get("provider") == {"only": ["Acme"]} for b in chat_bodies(log))
    assert p.get("deployment.route_pref_used")["provider"] == {"only": ["Acme"]}
    assert p.get("deployment.served_by") == "Acme"
    log2 = []
    p2, _ = probe(lz, "router-acme", log=log2, route_pref=["none"])
    assert all("provider" not in b for m, u, b in log2 if isinstance(b, dict))
    assert p2.get("deployment.route_pref_used") is None
    lz.close()


def test_q2_cli_prints_the_stored_preference_to_stderr(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    db = tmp_path / "c.db"
    lz = ModelLens(db, tmp_path / "out")
    probe(lz, "router-acme")
    probe(lz, "router-acme", route_pref=["pin:acme"])
    lz.close()
    monkeypatch.setattr(ep, "requests_transport", rc.stub("router-acme"))
    args = ["--db", str(db), "probe", BASE, "--model", RM, "--no-guardrails"]
    r = CliRunner().invoke(cli.main, args, env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert "route preference: pin:Acme (stored)" in r.stderr
    r = CliRunner().invoke(cli.main, args + ["--route-pref", "none"], env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0 and "(stored)" not in r.stderr


def test_q2_no_stored_preference_no_line(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(ep, "requests_transport", rc.stub("router-acme"))
    args = ["--db", str(tmp_path / "c.db"), "probe", BASE, "--model", RM, "--no-guardrails"]
    for _ in range(2):
        r = CliRunner().invoke(cli.main, args, env={"MODELLENS_API_KEY": KEY})
        assert r.exit_code == 0 and "route preference" not in r.stderr + r.stdout
