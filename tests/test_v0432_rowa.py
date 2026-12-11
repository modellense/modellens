# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.2 (plan; review M1-M4): backlog row A, follow-ups to 0.43.0 and the owner's
real OpenRouter run. Offline: FakeAPI and scripts/test_server.py's stubs in process, RDAP replies from its RDAP modes."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

import stub_harness as rc
from modellens import cli, drift, hooks, hostinfo, plugins, routing
from modellens.detectors import endpoint as ep
from modellens.hostinfo import store as hstore
from modellens.service import ModelLens
from modellens.testing import FakeAPI

from test_v0420_hostinfo import ORIGIN, Net, env, forbid_net, invoke, run_lookup  # noqa: F401 — env is a fixture
from test_v0430_endpoints import POLL, QUICK, M, Rec

KEY = "sk-test-v0432-rowa-0123456789abcdef"
TS = rc.test_server()
RM = TS.ROUTER_MODEL


def run(tmp_path, monkeypatch, api, args):
    monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


def lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.delenv("MODELLENS_KEY_ALIAS", raising=False)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    return h


@pytest.fixture
def none_pid(tmp_path, monkeypatch, home):
    """A profile stored by a NAME probe of the remote `auth: none` endpoint pollinations (v0.43.0)."""
    r = run(tmp_path, monkeypatch, Rec(), ["probe", "pollinations", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    lz = lens(tmp_path)
    try:
        p = lz.store.find_by_target("endpoint", POLL, M)
        assert ep.stored_auth_header(p) == ep.NO_AUTH
        return p.id
    finally:
        lz.close()


# ================================================================ AT1 drift --auth-header on an auth: none profile
@pytest.mark.parametrize("extra", [[], ["--plan-only"], ["--repeat", "2"]])
def test_at1_one_profile_is_refused_before_anything(tmp_path, monkeypatch, none_pid, extra):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["drift", none_pid, "--auth-header", "bearer", *extra])
    assert r.exit_code == 2, r.output
    assert drift.AUTH_NONE_REFUSAL in r.output and api.sent == []


def test_at1_sweep_notes_the_skipped_profile_and_applies_the_header_to_the_others(tmp_path, monkeypatch, none_pid):
    r = run(tmp_path, monkeypatch, Rec(), ["probe", "http://127.0.0.1:9/v1", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    lz = lens(tmp_path)
    try:
        other = lz.store.find_by_target("endpoint", "http://127.0.0.1:9/v1", M)
        other.target.api_style = "anthropic"          # a style where --auth-header bearer changes the header
        lz.store.save(other)
    finally:
        lz.close()
    from modellens import keys
    keys.bind("http://127.0.0.1:9")   # v0.60.0 (owner item 1): a loopback host gets the key once bound
    r = run(tmp_path, monkeypatch, Rec(), ["drift", "--all", "--auth-header", "bearer", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    assert "--auth-header not applied to 1 profile that send no key (auth: none)" in r.stderr
    assert none_pid in r.stderr and other.id not in r.stderr
    creds = [t["credentials"] for t in json.loads(r.stdout)["targets"]]
    assert {"sent": False, "reason": "auth: none endpoint"} in creds
    assert any(c.get("header") == "authorization: bearer" for c in creds)


def test_at1_sweep_of_the_auth_none_profile_runs_without_a_key(tmp_path, monkeypatch, none_pid):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["drift", "--all", "--auth-header", "bearer",
                                         "--host-interval", "0"])
    assert r.exit_code in (0, 3), r.output
    assert "not applied to 1 profile" in r.stderr and api.sent and api.keyed() == []


# ================================================================ AT2 drift's text plan line names `retry after`
def test_at2_drift_plan_line_names_retry_after(tmp_path, monkeypatch, home):
    lz = lens(tmp_path)
    p, _ = lz.probe("http://127.0.0.1:9/v1", "gpt-4o-2024-08-06", transport=FakeAPI(), guardrails=False)
    lz.close()
    r = run(tmp_path, monkeypatch, FakeAPI(), ["drift", p.id, "-v"])
    assert r.exit_code == 0, r.output
    line = next(ln for ln in r.stderr.splitlines() if ln.startswith("drift: at least"))
    assert line.endswith(f"retry after 0-{ep.RETRY_BUDGET})"), line
    assert "] retry after" not in r.stderr                      # still no step line of its own


# ================================================================ AT3 no key alias when no key is sent
class Plans:
    name, version, api = "plans", "0.0.1", 2

    def __init__(self):
        self.plans = []

    def before_requests(self, plan):
        self.plans.append(plan)


def test_at3_auth_none_plans_carry_no_key_and_create_no_salt(tmp_path, monkeypatch, none_pid, home):
    rec = Plans()
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    for extra in (["--plan-only"], []):
        r = run(tmp_path, monkeypatch, Rec(), ["drift", none_pid, *extra])
        assert r.exit_code in (0, 3), r.output
    r = run(tmp_path, monkeypatch, Rec(), ["probe", "pollinations", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    assert len(rec.plans) == 3 and {p.key_alias for p in rec.plans} == {"no-key"}
    assert not (home / "key-alias-salt").exists()
    rec.plans.clear()                                            # a keyed profile is unchanged
    r = run(tmp_path, monkeypatch, Rec(), ["probe", POLL, "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    assert rec.plans[0].key_alias.startswith("key-") and rec.plans[0].key_alias != "key-unsalted"
    assert (home / "key-alias-salt").exists()


def test_at3_make_plan_unit(home):
    prof_none = type("P", (), {"get": lambda self, f: ep.NO_AUTH if f == "deployment.auth_header_used" else None})()
    rec = Plans()
    from unittest import mock
    with mock.patch.object(plugins, "active", lambda: [rec]):
        plan = hooks.make_plan("drift", POLL, "openai", M, KEY, [], profile=prof_none)
        assert plan.key_alias == "no-key"
        plan = hooks.make_plan("probe", POLL, "openai", M, KEY, [], auth_header=ep.NO_AUTH)
        assert plan.key_alias == "no-key"
    assert not (home / "key-alias-salt").exists()


# ================================================================ AT4 a stored auth: none profile is drifted fully
def test_at4_no_key_drift_of_auth_none_profile_runs_the_full_plan_and_stores(tmp_path, monkeypatch, none_pid):
    monkeypatch.delenv("MODELLENS_API_KEY")
    assert drift.no_key_remote(None, POLL)                       # a remote host (not loopback/private)
    lz = lens(tmp_path)
    before = lz.get(none_pid).get("deployment.drift_checked_at")
    lz.close()
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["drift", none_pid])
    assert r.exit_code == 0, r.output
    assert any(m == "POST" for m, _, _ in api.sent) and api.keyed() == []
    assert "listing only" not in r.output and "MODELLENS_API_KEY" not in r.output
    lz = lens(tmp_path)
    after = lz.get(none_pid).get("deployment.drift_checked_at")
    lz.close()
    assert after and after != before
    r = run(tmp_path, monkeypatch, api, ["drift", none_pid, "--plan-only", "--json"])
    t = json.loads(r.stdout)["targets"][0]
    assert t["credentials"] == {"sent": False, "reason": "auth: none endpoint"}
    assert [s["name"] for s in t["stages"]][:2] == ["models", "sampling check"]


def test_at4_reason_wins_over_no_key_set(home):
    prof_none = type("P", (), {"get": lambda self, f: ep.NO_AUTH if f == "deployment.auth_header_used" else None})()
    assert ep.credential_origin(POLL, "openai", None, profile=prof_none) == {"sent": False,
                                                                           "reason": "auth: none endpoint"}
    assert ep.credential_origin(POLL, "openai", None) == {"sent": False, "reason": "no key set"}
    assert ep.credential_origin(POLL, "openai", KEY, no_key=True)["reason"] == "--no-key"


# ================================================================ AT5 served_by from the sampling check's reply
def provider_stub(mode, provider, log=None):
    inner = rc.stub(mode, log)

    def transport(method, url, headers, body):
        status, hdrs, data = inner(method, url, headers, body)
        if method == "POST" and status == 200 and isinstance(data, dict) and "choices" in data:
            data = {**data, "provider": provider}
        return status, hdrs, data
    return transport


def probe(lz, mode, provider, **kw):
    return lz.probe(rc.BASE, RM, "openai", api_key=KEY, guardrails=False,
                    transport=provider_stub(mode, provider), intensity=3, **kw)


def served(p):
    return [(e.value, e.source) for e in p.evidence if e.field == routing.SERVED_FIELD]


def test_at5_reply_provider_is_stored_when_generation_reports_nothing(tmp_path, home):
    lz = lens(tmp_path)
    try:
        p, d = probe(lz, "router-gen404", "Nvidia", route_pref=["only=Nvidia"])
        assert d["generation"] == "not reported"
        assert served(p) == [("Nvidia", ep.REPLY_PROVIDER_SOURCE)] and p.get(routing.SERVED_FIELD) == "Nvidia"
        e = next(e for e in p.evidence if e.source == ep.REPLY_PROVIDER_SOURCE)
        assert e.confidence == routing.SERVED_CONF and "named in its reply" in e.note
        q, _ = probe(lz, "router-gen404", "Nvidia")             # no preference: no lookup at all
        assert served(q) == [("Nvidia", ep.REPLY_PROVIDER_SOURCE)]
        assert any(link["source"] == "served_by" for link in lz.store.provider("Nvidia")[1])
    finally:
        lz.close()


def test_at5_generation_answer_wins(tmp_path, home):
    lz = lens(tmp_path)
    try:
        p, d = probe(lz, "router-acme", "Nvidia", route_pref=["only=Acme"])
        assert served(p) == [("Acme", routing.SERVED_SOURCE)]
        log = []
        r = lz.drift(p.id, transport=provider_stub("router-acme", "Nvidia", log), api_key=KEY)
        assert served(lz.get(p.id)) == [("Acme", routing.SERVED_SOURCE)] and r.code == 0
    finally:
        lz.close()


def test_at5_drift_replaces_it_and_reports_no_drift(tmp_path, home):
    lz = lens(tmp_path)
    try:
        p, _ = probe(lz, "router-gen404", "Nvidia")
        r = lz.drift(p.id, transport=provider_stub("router-gen404", "OtherProv"), api_key=KEY)
        assert r.code == drift.EXIT_OK, (r.changes, r.notes)
        assert not any("served" in c["signal"] and c["signal"] != "served id" for c in r.changes)
        assert served(lz.get(p.id)) == [("OtherProv", ep.REPLY_PROVIDER_SOURCE)]
    finally:
        lz.close()


def test_at5_pin_of_another_provider_gives_the_finding(tmp_path, home):
    lz = lens(tmp_path)
    try:
        p, _ = probe(lz, "router-gen404", "Nvidia", route_pref=["only=Acme"])
        assert "routing: pinned Acme but served by Nvidia" in (p.get("deployment.listing_findings") or [])
    finally:
        lz.close()


# ================================================================ AT6 "(N API calls)" = requests sent to the endpoint
class Hop(FakeAPI):
    """FakeAPI counting every transport call; the first chat POST answers 307 to another path under the base."""

    def __init__(self):
        super().__init__()
        self.count, self.hopped = 0, False

    def __call__(self, method, url, headers, body):
        self.count += 1
        if method == "POST" and not self.hopped:
            self.hopped = True
            return 307, {"location": "/v1/alt/chat/completions"}, {}
        return super().__call__(method, url, headers, body)


@pytest.mark.parametrize("intensity", [None, "1", "2", "3", "5", "9"])    # backlog 155: every stage, not only level 0
def test_at6_api_calls_equal_the_requests_sent(tmp_path, monkeypatch, home, intensity):
    api = Hop()
    extra = [] if intensity is None else ["--intensity", intensity]
    r = run(tmp_path, monkeypatch, api, ["probe", "http://127.0.0.1:9/v1", "--model", "gpt-4o-2024-08-06", *extra])
    assert r.exit_code == 0, r.output
    assert api.hopped and any(u.endswith("/v1/models") for _, u, _ in api.log)
    assert r.stdout.rstrip().endswith(f"({api.count} API calls)"), r.stdout[-200:]
    if intensity not in (None, "1"):                                # the service stage really ran
        assert any(u.endswith("/mll-service-probe-not-found") for _, u, _ in api.log)


# ================================================================ AT7 no dns.json when the domain stage is 0
def _plan(tmp, *args):
    doc = json.loads(invoke(tmp, "endpoints", "lookup", *args, "--plan-only", "--json").stdout)
    return {s["name"]: s["requests_max"] for s in doc["targets"][0]["stages"]}


def test_at7_fresh_domain_rows_plan_and_send_no_dns_json(env, monkeypatch):
    run_lookup(["chat.example.net"], Net())
    assert "example.net" in hstore.read()["domain_rdap"]
    monkeypatch.setenv(hostinfo.BOOTSTRAP_ENV, "http://127.0.0.1:9432/rdap/")    # stored bootstrap copies: stale
    forbid_net(monkeypatch)
    plan = _plan(env["tmp"], "https://chat.example.net")
    assert plan["rdap domain"] == 0 and plan["rdap bootstrap"] == 2               # ipv4.json, ipv6.json only
    net = Net()
    r = invoke(env["tmp"], "endpoints", "lookup", "https://chat.example.net", net=net, monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    assert not any(p.endswith("dns.json") for p in net.rdap())


def test_at7_cut_without_a_domain_request_plans_and_sends_no_dns_json(env, monkeypatch):
    args = ["https://two.example.net", "https://chat.example.net", "--max-requests", "6"]
    forbid_net(monkeypatch)
    plan = _plan(env["tmp"], *args)
    assert plan["rdap domain"] == 0 and plan["rdap bootstrap"] == 2 and sum(plan.values()) == 6
    net = Net()
    r = invoke(env["tmp"], "endpoints", "lookup", *args, "--json", net=net, monkeypatch=monkeypatch)
    paths = net.rdap()
    assert not any(p.endswith("dns.json") for p in paths) and not any("/domain/" in p for p in paths), r.output
    sent = {"rdap bootstrap": sum(p.endswith(".json") for p in paths), "dns": len(env["resolved"]),
            "rdap ip": sum("/ip/" in p for p in paths)}
    assert all(sent[k] <= plan[k] for k in sent), (sent, plan)


def test_at7_capped_unit_keeps_dns_json_with_its_domain_request():
    hosts = ["api.openai.example"]
    now = hostinfo.now_iso()
    kw = dict(refresh=False, now=now, base=hostinfo.BOOTSTRAP_URL)
    sp, tiers = hostinfo.spans(hosts, {}, **kw), hostinfo.tiers(hosts, {}, **kw)
    assert hostinfo.dns_bootstrap(hosts, {}, **kw)
    for limit in range(1, 12):
        stages, _ = hostinfo.capped(sp, limit, tiers, dns_boot=True)
        got = {s.name: s.requests_max for s in stages}
        assert sum(got.values()) <= limit
        # dns.json is the third bootstrap file: planned exactly when a domain request is
        assert (got["rdap bootstrap"] == 3) == (got["rdap domain"] > 0), (limit, got)


def test_fld_note_probe_line_names_the_reply_claim(capsys):
    """v0.43.2: the probe's served-by line shows the reply's claim when the lookup reported nothing."""
    from modellens import cli as c
    from modellens.schemas import Evidence as Ev

    class P:
        def __init__(self, ev):
            self.evidence = ev

        def get(self, f):
            return next((e.value for e in self.evidence if e.field == f), None)
    reply = P([Ev(field="deployment.served_by", value="Nvidia", confidence=0.8, source="endpoint:response.provider")])
    c._print_routing(reply, {"generation": "not reported"})
    assert "served by (claimed by the router): Nvidia (named in its reply)" in capsys.readouterr().out
    c._print_routing(P([]), {"generation": "not reported"})
    assert "served by (claimed by the router): not reported" in capsys.readouterr().out
