# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.42.0 (plan): host details for endpoints (DNS, RDAP, registry country).

Offline: the resolver is MODELLENS_RESOLVER_OVERRIDE (documentation addresses only; the system resolver is never
asked), every bootstrap and RDAP reply comes from scripts/test_server.py's RDAP_MODES (`rdap_reply`, SYNTHETIC values)
through an in-process transport, and pacing runs on a fake clock (no sleep).
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from click.testing import CliRunner

import stub_harness as rc
from modellens import cli, endpoints, hooks, hostinfo, plugin_api
from modellens.detectors import endpoint as ep
from modellens.hostinfo import rdap
from modellens.hostinfo import store as hstore
from modellens.service import ModelLens

TS = rc.test_server()
ORIGIN = "http://127.0.0.1:9431"
KEY = "sk-hostinfo-test-0123456789abcdef"
RESOLVE = {"api.example.com": ["192.0.2.10", "2001:db8::5", "10.0.0.1"],
           "a.example.co.uk": ["203.0.113.7"],
           "chat.example.net": ["192.0.2.10"],
           "two.example.net": ["192.0.2.10", "198.51.100.5", "203.0.113.9"],
           "redir.example.com": ["192.0.2.10"], "out.example.com": ["192.0.2.20"],
           "chain.example.com": ["192.0.2.30"],
           "inside.example.com": ["10.0.0.1", "127.0.0.1", "100.64.0.1", "::ffff:10.0.0.1", "fe80::1%en0"],
           "xn--bcher-kva.example.com": ["192.0.2.10"]}
PERSON = (TS.RDAP_PERSON, TS.RDAP_EMAIL, TS.RDAP_PHONE, TS.RDAP_STREET)


class Net:
    """An in-process transport over `rdap_reply` (and, for probes, the chat stub app); `log` = (method, url, thread)."""

    def __init__(self, mode: str = "rdap-stub", chat=None):
        self.mode, self.chat, self.log = mode, chat, []

    def __call__(self, method, url, headers, body, **kw):
        u = urlsplit(url)
        self.log.append((method, url, threading.current_thread().name, dict(headers)))
        got = TS.rdap_reply(self.mode, method, u.path, f"{u.scheme}://{u.netloc}") if u.path.startswith("/rdap/") \
            else None
        if got is None and self.chat is not None:
            r = self.chat.request(method, u.path + (f"?{u.query}" if u.query else ""), json=body, headers=headers)
            status, raw, hdrs = r.status_code, r.content, dict(r.headers)
        elif got is None:
            status, raw, hdrs = 404, b'{"errorCode": 404}', {}
        else:
            status, doc, hdrs = got
            raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        raw, cut = ep.read_capped(iter([raw[i:i + 65536] for i in range(0, len(raw), 65536)]),
                                  kw.get("max_bytes", ep.MAX_LISTING_BYTES))
        return status, {str(k).lower(): v for k, v in hdrs.items()}, ep.parse_body(raw, cut)

    def rdap(self) -> list[str]:
        return [urlsplit(u).path for _, u, _, _ in self.log if "/rdap/" in u]


@pytest.fixture
def env(monkeypatch, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    monkeypatch.setenv(hostinfo.BOOTSTRAP_ENV, ORIGIN + "/rdap/")
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, json.dumps(RESOLVE))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    clock, sleeps = [1000.0], []

    def sleep(s):
        sleeps.append(s)
        clock[0] += s
    monkeypatch.setattr(hostinfo, "CLOCK", lambda: clock[0])
    monkeypatch.setattr(hostinfo, "SLEEP", sleep)
    calls = []
    real = hostinfo._override
    monkeypatch.setattr(hostinfo, "_override", lambda raw, h: calls.append(h) or real(raw, h))
    monkeypatch.setattr(hostinfo, "SYSTEM_RESOLVE", lambda h: pytest.fail(f"system resolver asked for {h}"))
    yield {"home": home, "sleeps": sleeps, "resolved": calls, "tmp": tmp_path}


def user_endpoints(home: Path, *entries):
    doc = {"version": 1, "endpoints": [{"name": n, "base_url": u, "api_style": "openai", "auth": "bearer",
                                        **({"region": r} if r else {})} for n, u, r in entries]}
    (home / "endpoints.yaml").write_text(yaml.safe_dump(doc))


def run_lookup(hosts, net, **kw):
    with hooks.command("endpoints lookup", None):
        run = hostinfo.lookup(hosts, transport=net, limit=kw.pop("limit", 200), **kw)
    hostinfo.save(run)
    return run


def invoke(tmp, *args, net=None, monkeypatch=None):
    if net is not None and monkeypatch is not None:
        monkeypatch.setattr(ep, "requests_transport", net)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args])


def stage_map(doc):
    t = doc["targets"][0]
    return {s["name"]: (s["requests_min"], s["requests_max"], s["credentials"]) for s in t["stages"]}, t


def store_bytes(home: Path) -> bytes:
    p = home / hstore.FILE
    return p.read_bytes() if p.exists() else b""


def forbid_net(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("a request was sent")
    monkeypatch.setattr(ep, "requests_transport", boom)


# ================================================================ AT1 plan only
def test_at1_plan_only_one_name_exact_counts(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    forbid_net(monkeypatch)
    r = invoke(env["tmp"], "endpoints", "lookup", "exapi", "--plan-only", "--json")
    assert r.exit_code == 0, r.output
    st, t = stage_map(json.loads(r.stdout))
    per = hostinfo.PER_GET
    assert st == {"rdap bootstrap": (0, 3, "none"), "dns": (1, 1, "none"), "rdap ip": (0, 4 * per, "none"),
                  "rdap domain": (0, 2 * per, "none")}
    assert t["credentials"] == {"sent": False, "reason": hostinfo.NO_KEY_REASON} and t["provider"] == "rdap"
    assert env["resolved"] == [] and not (env["home"] / hstore.FILE).exists()


def test_at1_plan_only_one_url_and_text(env, monkeypatch):
    forbid_net(monkeypatch)
    r = invoke(env["tmp"], "endpoints", "lookup", "https://example.net/v1", "--plan-only")
    assert r.exit_code == 0, r.output
    per = hostinfo.PER_GET
    assert (f"plan: endpoints lookup: 1–{3 + 1 + 4 * per + per} requests [rdap bootstrap 0–3, dns 1, "
            f"rdap ip 0–{4 * per}, rdap domain 0–{per}]") in r.stdout
    assert "credentials: none (RDAP needs none)" in r.stdout and "nothing was sent" in r.stdout
    assert env["resolved"] == [] and not (env["home"] / hstore.FILE).exists()


def test_at1_plan_only_all_with_reuse(env, monkeypatch):
    forbid_net(monkeypatch)
    eps, _ = endpoints.load()
    hosts = sorted({hostinfo.host_of(e.base_url) for e in eps if not e.local})
    r = invoke(env["tmp"], "endpoints", "lookup", "--all", "--plan-only", "--json", "--max-requests", "2000")
    st, _ = stage_map(json.loads(r.stdout))
    assert st["dns"][:2] == (0, len(hosts)) and st["rdap bootstrap"][1] == 3     # cut at 2000: minima 0 (M1)
    # reuse: fresh bootstrap files and domain rows cut the plan (shared hosts are planned once)
    now = hostinfo.now_iso()
    rows = {"bootstrap": [{"url": ORIGIN + "/rdap/" + f, "file": f, "fetched_at": now, "services": []}
                          for f in rdap.KINDS.values()],
            "domain_rdap": [{"domain": c, "result": "ok", "looked_at": now, "reader": rdap.READER} for h in hosts
                            for c in hostinfo._domain_candidates(h)[:1]]}
    hstore.write(rows)
    before = store_bytes(env["home"])
    r2 = invoke(env["tmp"], "endpoints", "lookup", "--all", "--plan-only", "--json", "--max-requests", "2000")
    st2, _ = stage_map(json.loads(r2.stdout))
    assert st2["rdap bootstrap"][1] == 0 and st2["rdap domain"][1] == 0 and st2["dns"] == st["dns"]
    assert store_bytes(env["home"]) == before and env["resolved"] == []
    # the cut: --max-requests caps the stages in order and the document says so
    r3 = invoke(env["tmp"], "endpoints", "lookup", "--all", "--plan-only", "--json", "--max-requests", "20")
    doc = json.loads(r3.stdout)
    assert doc["targets"][0]["requests_max"] == 20 and any("--max-requests" in n for n in doc["notes"])


def test_at1_probe_plan_only_intensity_2_adds_keyless_stage(env, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    forbid_net(monkeypatch)
    r = invoke(env["tmp"], "probe", "https://api.example.com/v1", "--model", "m", "--intensity", "2", "--plan-only",
               "--json")
    assert r.exit_code == 0, r.output
    st = {s["name"]: s for s in json.loads(r.stdout)["targets"][0]["stages"]}
    hd = st[hostinfo.STAGE]
    assert list(st)[-1] == hostinfo.STAGE and hd["credentials"] == "none" and "RDAP registries" in hd["to"]
    assert (hd["requests_min"], hd["requests_max"]) == (1, 3 + 1 + 4 * hostinfo.PER_GET + 2 * hostinfo.PER_GET)
    text = invoke(env["tmp"], "probe", "https://api.example.com/v1", "--model", "m", "--intensity", "2",
                  "--plan-only").stdout
    assert "host details 1–" in text and "(no credentials, to the resolver and the RDAP registries" in text
    one = invoke(env["tmp"], "probe", "https://api.example.com/v1", "--model", "m", "--intensity", "1", "--plan-only",
                 "--json")
    assert hostinfo.STAGE not in {s["name"] for s in json.loads(one.stdout)["targets"][0]["stages"]}
    local = invoke(env["tmp"], "probe", "http://127.0.0.1:9/v1", "--model", "m", "--intensity", "3", "--plan-only",
                   "--json")
    assert hostinfo.STAGE not in {s["name"] for s in json.loads(local.stdout)["targets"][0]["stages"]}
    assert env["resolved"] == [] and not (env["home"] / hstore.FILE).exists()


def test_at1_resolver_refuses_under_plan_only():
    tok = hooks.PLAN_ONLY.set(True)
    try:
        with pytest.raises(hooks.PlanOnlyBreach):
            hostinfo.resolve("api.example.com")
    finally:
        hooks.PLAN_ONLY.reset(tok)


# ================================================================ AT2 lookup against the stub
def test_at2_lookup_stores_the_stub_fields(env):
    net = Net()
    run = run_lookup(["api.example.com", "a.example.co.uk"], net)
    assert not run.failed and run.sent == 2 + len(net.rdap())       # two DNS lookups + every GET
    k = hstore.read()
    a = k["ip_rdap"]["192.0.2.10"]
    assert (a["cidr"], a["name"], a["holder"], a["country"], a["registered"], a["last_changed"], a["result"]) == (
        "192.0.2.0/25", "EXAMPLE-NET-A", "Example Networks A", "US", "2001-02-03", "2024-05-06", "ok")
    assert a["registry"] == "127.0.0.1/rdap/rir-a"
    assert k["ip_rdap"]["2001:db8::5"]["country"] == "NL" and "10.0.0.1" not in k["ip_rdap"]
    d = k["domain_rdap"]["example.com"]
    assert (d["registrar"], d["created"], d["expires"], d["nameservers"], d["status"]) == (
        "Example Registrar LLC", "1995-08-14", "2030-08-13", ["ns1.example.net", "ns2.example.net"],
        ["client transfer prohibited"])
    h = k["host_lookup"]["api.example.com"]
    assert [x["class"] for x in h["addresses"]] == ["public", "private", "public"] and h["domain"] == "example.com"
    assert k["host_lookup"]["a.example.co.uk"]["domain"] == "example.co.uk"
    assert {ORIGIN + "/rdap/" + f for f in ("ipv4.json", "ipv6.json", "dns.json")} == set(k["bootstrap"])
    raw = store_bytes(env["home"])
    assert not any(p.encode() in raw for p in PERSON)
    for args in (["endpoints", "show", "https://api.example.com/v1"],
                 ["endpoints", "show", "https://api.example.com/v1", "--json"]):
        out = invoke(env["tmp"], *args).stdout
        assert "Example Networks A" in out and not any(p in out for p in PERSON)
    assert (env["home"] / hstore.FILE).stat().st_mode & 0o777 == 0o600
    for _, _, _, headers in net.log:            # keyless: no credential header on any request
        assert not {"authorization", "x-api-key"} & {k.lower() for k in headers}


def test_at2_hostile_strings_scrubbed_escaped_cut(env):
    net = Net("rdap-hostile")
    run_lookup(["api.example.com"], net)
    k = hstore.read()
    a = k["ip_rdap"]["192.0.2.10"]
    assert a["holder"].startswith("Org ") and TS.RDAP_PERSON not in a["holder"]       # the org, not a kind-less person
    for v in (a["holder"], a["name"]):
        assert "\x1b" not in v and "\x07" not in v and len(v) <= rdap.STR_MAX
    assert TS.RDAP_KEY_SHAPED not in a["holder"]
    d = k["domain_rdap"]["example.com"]
    assert len(d["nameservers"]) == rdap.LIST_MAX and TS.RDAP_KEY_SHAPED not in d["registrar"]
    assert "\x1b" not in d["registrar"]
    raw = store_bytes(env["home"])
    assert not any(p.encode() in raw for p in PERSON)
    for t in ("ip_rdap", "domain_rdap", "host_lookup"):
        assert "\x1b" not in json.dumps(k[t], ensure_ascii=False)


def test_at2_through_the_stub_app(env):
    """The same replies through test_server's Starlette app (the trial's server)."""
    from starlette.testclient import TestClient
    c = TestClient(TS.make_stub_app(mode="rdap-stub"))

    def transport(method, url, headers, body, **kw):
        r = c.request(method, url, headers=headers)
        raw, cut = ep.read_capped(iter([r.content]), kw.get("max_bytes", ep.MAX_LISTING_BYTES))
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)
    run_lookup(["chat.example.net"], transport)
    k = hstore.read()
    assert k["ip_rdap"]["192.0.2.10"]["country"] == "US" and k["domain_rdap"]["example.net"]["result"] == "ok"


# ================================================================ AT3 transport
def test_at3_http_base_refused_and_override_rules(env, monkeypatch):
    net = Net("rdap-http-base")
    run_lookup(["chat.example.net"], net)
    assert not any("rdap.example.net" in u for _, u, _, _ in net.log)
    assert hstore.read()["ip_rdap"]["192.0.2.10"]["result"] == "no_service"
    assert not rdap.url_allowed("http://127.0.0.1:1/rdap/", False) and rdap.url_allowed("http://127.0.0.1:1/r/", True)
    assert not rdap.url_allowed("http://rdap.example.net/", True)
    monkeypatch.setenv(hostinfo.BOOTSTRAP_ENV, "http://rdap.example.net/")
    forbid_net(monkeypatch)
    r = invoke(env["tmp"], "endpoints", "lookup", "https://chat.example.net")
    assert r.exit_code == 2 and "loopback" in r.output


def test_at3_redirects_scoped_to_the_bootstrap(env):
    net = Net("rdap-redirect")
    run = run_lookup(["redir.example.com", "out.example.com", "chain.example.com"], net)
    k = hstore.read()
    assert k["ip_rdap"]["192.0.2.10"]["name"] == "EXAMPLE-NET-B-TRANSFERRED"       # followed within the bootstrap
    assert net.rdap().count("/rdap/rir-a/ip/192.0.2.10") == 1 and net.rdap().count("/rdap/rir-b/ip/192.0.2.10") == 1
    assert not any("127.0.0.2" in u for _, u, _, _ in net.log)                    # outside: never sent
    hosts = {h["host"]: h for h in run.hosts}
    assert "referred outside the bootstrap" in hosts["out.example.com"]["note"]
    assert "more than 3 redirects" in hosts["chain.example.com"]["note"]
    assert sum("192.0.2.30" in p for p in net.rdap()) == 1 + rdap.MAX_HOPS           # every hop counted
    assert run.failed and run.sent == 3 + len(net.rdap())


@pytest.mark.parametrize("host,asked", [("chat.example.net", ["example.net"]),
                                        ("a.example.co.uk", ["co.uk", "example.co.uk"]),
                                        ("xn--bcher-kva.example.com", ["example.com"])])
def test_at3_domain_candidates(env, host, asked):
    net = Net()
    run_lookup([host], net)
    assert [p.rsplit("/", 1)[1] for p in net.rdap() if "/domain/" in p] == asked
    assert hostinfo._domain_candidates("single") == [] and hostinfo._domain_candidates("192.0.2.1") == []
    assert len(hostinfo._domain_candidates("a.b.c.d.example.com")) == hostinfo.MAX_DOMAIN_GETS


def test_at3_429_ends_that_registry(env):
    net = Net("rdap-429")
    run = run_lookup(["two.example.net"], net)
    assert sum("/rir-a/ip/" in p for p in net.rdap()) == 1          # 192.0.2.10 asked; 198.51.100.5 never
    k = hstore.read()["ip_rdap"]
    assert "192.0.2.10" not in k and "198.51.100.5" not in k and k["203.0.113.9"]["result"] == "ok"
    assert run.failed and "429" in run.hosts[0]["note"]


@pytest.mark.parametrize("mode,word", [("rdap-huge", "512 KiB"), ("rdap-deep", "not an RDAP JSON object")])
def test_at3_oversize_and_deep_refused(env, mode, word):
    run = run_lookup(["chat.example.net"], Net(mode))
    assert run.failed and word in run.hosts[0]["note"] and "192.0.2.10" not in hstore.read()["ip_rdap"]


def test_at3_pacing_per_registry_host(env):
    net = Net()
    run_lookup(["api.example.com"], net)
    n = len(net.rdap())
    assert env["sleeps"] and len(env["sleeps"]) == n - 1 and all(s >= hostinfo.PACE - 1e-9 for s in env["sleeps"])


def test_at3_budget_stops_and_keeps_what_answered(env):
    net = Net()
    run = run_lookup(["chat.example.net", "a.example.co.uk"], net, limit=3)
    # v0.47.0 (recorded exception): a cut is `run.cut`, not a failure (was run.failed)
    assert run.sent == 3 and run.stopped and run.cut and not run.failed
    assert [h["status"] for h in run.hosts][-1] == "not looked up"


# ================================================================ AT4 private / loopback / local-only / URLs
def test_at4_non_public_addresses_get_no_rdap(env):
    net = Net()
    run = run_lookup(["inside.example.com"], net)
    assert net.log == [] and not run.failed
    h = run.hosts[0]
    assert [a["class"] for a in h["addresses"]] == ["private", "loopback", "private", "private"]   # four kept
    assert "no public address" in h["note"]
    for a, cls in (("::ffff:10.0.0.1", "private"), ("fe80::1%en0", "private"), ("100.64.0.1", "private"),
                   ("127.0.0.1", "loopback"), ("192.0.2.1", "public")):
        assert hostinfo.classify(a) == cls
    assert hostinfo.probe_span("https://10.0.0.1/v1", 3) is None and hostinfo.probe_span("http://localhost:1/", 3) is None


def test_at4_local_only_refuses(env):
    with hooks.local_only() as state:
        with pytest.raises(hooks.LocalOnlyBreach):
            hostinfo.resolve("api.example.com")
        with pytest.raises(hooks.LocalOnlyBreach):
            hostinfo.lookup(["api.example.com"], transport=Net(), limit=10)
    assert state["breaches"] == 2 and env["resolved"] == []


@pytest.mark.parametrize("url", ["https://user:pw@api.example.com/v1", "https://api.example.com/v1?key=x",
                                 "https://api.example.com/v1#frag", "ftp://api.example.com/"])
def test_at4_url_arguments_hostname_only(env, monkeypatch, url):
    forbid_net(monkeypatch)
    r = invoke(env["tmp"], "endpoints", "lookup", url)
    assert r.exit_code == 2 and not (env["home"] / hstore.FILE).exists() and env["resolved"] == []
    assert "pw" not in r.output and "key=x" not in r.output


# ================================================================ AT5 region
@pytest.mark.parametrize("region,codes", sorted(hostinfo.REGION_COUNTRIES.items()))
def test_at5_region_table(region, codes):
    assert hostinfo.compare(region, list(codes)) == "same"
    assert hostinfo.compare(region, ["ZZ"]) == "differs"


def test_at5_global_local_never_compared():
    for r in ("global", "local", None, "Mars", ""):
        assert hostinfo.compare(r, ["US"]) is None
    assert hostinfo.compare("US", []) is None


def test_at5_mismatch_wording_and_files_unchanged(env, monkeypatch):
    user_endpoints(env["home"], ("exsg", "https://api.example.com/v1", "Singapore"),
                   ("excn", "https://a.example.co.uk/v1", "Singapore"))
    files = [endpoints.FILE, env["home"] / "endpoints.yaml"]
    before = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
    r = invoke(env["tmp"], "endpoints", "lookup", "exsg", "excn", net=Net(), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    out = invoke(env["tmp"], "endpoints", "show", "exsg").stdout
    assert f"listed region Singapore: {hostinfo.DIFFERS}" in out and hostinfo.REGION_NOTE in out
    assert "listed region Singapore: same as the listed region" in invoke(env["tmp"], "endpoints", "show",
                                                                         "excn").stdout
    assert [hashlib.sha256(f.read_bytes()).hexdigest() for f in files] == before


# ================================================================ AT6 probe
def _chat():
    from starlette.testclient import TestClient
    return TestClient(TS.make_stub_app(mode=None, max_requests=2000))


def _norm(p):
    return sorted((e.field, e.source, json.dumps(e.value, sort_keys=True, default=str)) for e in p.evidence
                  if e.field not in ("deployment.timing", "deployment.listing_read"))


def test_at6_probe_runs_host_details_last(env, monkeypatch):
    records = []

    class Fake:
        name, api = "fake", 2

        def after_request(self, r):
            records.append(r)
    monkeypatch.setattr(hooks, "_listeners", lambda m: [Fake()] if m == "after_request" else [])
    net = Net(chat=_chat())
    lens = ModelLens(env["tmp"] / "db.sqlite", env["tmp"] / "out")
    try:
        p, details = lens.probe("https://api.example.com/v1", "qwen2.5-0.5b-instruct", transport=net, api_key=KEY,
                                intensity=2)
        assert details["host_details"]["status"] == "ok"
        first_rdap = next(i for i, (_, u, _, _) in enumerate(net.log) if "/rdap/" in u)
        assert all("/rdap/" in u for _, u, _, _ in net.log[first_rdap:])          # the last stage
        rd = [r for r in records if r.path.startswith("/rdap/")]
        assert rd and all((r.provider, r.key_alias, r.command) == ("rdap", "none", "probe") for r in rd)
        assert all(r.provider != "rdap" for r in records if not r.path.startswith("/rdap/"))
        r = CliRunner().invoke(cli.main, ["--db", str(env["tmp"] / "db.sqlite"), "show", p.id])
        assert "  host: 192.0.2.10, 10.0.0.1, 2001:db8::5 · Example Networks A (NL, US, registry country)" in r.stdout
        assert "addresses the resolver gave on" in r.stdout
        # profile evidence is the same as a probe whose host details failed (resolver override without the host)
        monkeypatch.setenv(hostinfo.OVERRIDE_ENV, "{}")
        lens2 = ModelLens(env["tmp"] / "db2.sqlite", env["tmp"] / "out")
        try:
            p2, d2 = lens2.probe("https://api.example.com/v1", "qwen2.5-0.5b-instruct", transport=Net(chat=_chat()),
                                 api_key=KEY, intensity=2)
            assert d2["host_details"]["status"] == "failed" and "OVERRIDE" in d2["host_details"]["note"]
            assert _norm(p2) == _norm(p)
        finally:
            lens2.close()
    finally:
        lens.close()


def test_at6_intensity_1_none_and_failed_lookup_keeps_exit(env, monkeypatch):
    net = Net(chat=_chat())
    lens = ModelLens(env["tmp"] / "db.sqlite", env["tmp"] / "out")
    try:
        _, d = lens.probe("https://api.example.com/v1", "qwen2.5-0.5b-instruct", transport=net, api_key=KEY,
                          intensity=1)
        assert "host_details" not in d and not net.rdap() and env["resolved"] == []
    finally:
        lens.close()
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, "{}")
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = invoke(env["tmp"], "probe", "https://api.example.com/v1", "--model", "qwen2.5-0.5b-instruct", "--intensity",
               "2", net=Net(chat=_chat()), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    assert "note: host details: api.example.com:" in r.stdout


def test_at6_two_targets_one_registry_serially_each_address_once(env, monkeypatch):
    net = Net(chat=_chat())
    lens = ModelLens(env["tmp"] / "db.sqlite", env["tmp"] / "out")
    try:
        preps = [lens.prepare_probe(u, "qwen2.5-0.5b-instruct", api_key=KEY, intensity=2)
                 for u in ("https://chat.example.net/v1", "https://redir.example.com/v1")]
        notes = []
        rows = lens.probe_many(preps, transport=net, parallel=2, host_note=notes.append)
        assert [r.status for r in rows] == ["ok", "ok"] and notes == []
        ip = [p for p in net.rdap() if "/ip/" in p]
        assert ip == ["/rdap/rir-a/ip/192.0.2.10"]                               # shared address asked once
        assert {th for _, u, th, _ in net.log if "/rdap/" in u} == {threading.main_thread().name}
    finally:
        lens.close()


# ================================================================ AT7 `mll endpoints` list and --json
def _old_line(e) -> str:
    esc = ep.escape_control
    tag = " (local)" if e.local else (" (user)" if e.origin == "user" else "")
    return (f"{esc(e.name):<18} {e.api_style:<9} {e.auth:<9} {esc(e.region or ''):<18} "
            f"{esc(e.base_url)}{tag}")


def test_at7_list_old_lines_are_exact_prefixes(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "Singapore"))
    invoke(env["tmp"], "endpoints", "lookup", "exapi", net=Net(), monkeypatch=monkeypatch)
    out = invoke(env["tmp"], "endpoints").stdout.splitlines()
    eps, _ = endpoints.load()
    assert out[0] == f"{'NAME':<18} {'STYLE':<9} {'AUTH':<9} {'REGION':<18} BASE URL  MEASURED"
    for e, line in zip(eps, out[1:]):
        old = _old_line(e)
        assert line == old + "  " + ("NL,US*" if e.name == "exapi" else "-")      # fix round m1: cell last
    assert out[-1].startswith("* ") and hostinfo.DIFFERS in out[-1]


def test_at7_json_measured_added(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    invoke(env["tmp"], "endpoints", "lookup", "exapi", net=Net(), monkeypatch=monkeypatch)
    doc = json.loads(invoke(env["tmp"], "endpoints", "--json").stdout)
    eps, _ = endpoints.load()
    for e, row in zip(eps, doc):
        assert set(row) == set(e.row()) | {"measured", "listed_countries"} and {k: row[k] for k in e.row()} == e.row()
    m = {r["name"]: r["measured"] for r in doc}
    assert m["exapi"]["countries"] == ["NL", "US"] and m["exapi"]["compared"] == "differs"
    assert set(m["exapi"]) == {"countries", "looked_at", "compared", "note"}
    assert all(v is None for k, v in m.items() if k != "exapi")
    show = json.loads(invoke(env["tmp"], "endpoints", "show", "exapi", "--json").stdout)
    assert set(show) == {"endpoint", "host", "details", "measured", "note"} and show["host"] == "api.example.com"


def test_at7_command_tree_keeps_the_list_form():
    paths = {tuple(c["path"]): c for g in plugin_api.command_tree() for c in g["commands"]}
    assert ("endpoints",) in paths and any("--json" in q["opts"] for q in paths[("endpoints",)]["params"])
    assert paths[("endpoints", "lookup")]["sends_requests"] and not paths[("endpoints", "show")]["sends_requests"]
    assert not paths[("endpoints",)]["sends_requests"]


def test_doctor_names_the_store_and_creates_nothing(env):
    r = invoke(env["tmp"], "doctor")
    assert "Host details store: $MODELLENS_HOME/hostinfo.sqlite (not created yet)" in r.stdout
    assert not (env["home"] / hstore.FILE).exists()
    hstore.write({"bootstrap": [{"url": "x", "file": "dns.json", "fetched_at": "2026-11-29T00:00:00+00:00"}]})
    assert f"Host details store: {env['home'] / hstore.FILE}" in invoke(env["tmp"], "doctor").stdout


def test_shell_rows_and_request_commands():
    from modellens import shell
    assert ("endpoints", "lookup") in cli.REQUEST_COMMANDS
    assert shell.SUB_TABLE[("endpoints", "lookup")].model_param is None
    assert shell.SUB_TABLE[("endpoints", "show")].options is False
    assert shell.missing_rows(cli.main) == []


# ================================================================ robustness (seconds, not case counts)
def test_readers_never_raise_on_random_input():
    rng = random.Random(42)
    atoms = [None, 1, 1.5, True, "x", "\x1b", "a" * 500, [], {}, ["vcard", []], ["vcard", [["fn", {}, "text"]]]]

    def junk(d=0):
        r = rng.random()
        if d > 4 or r < 0.3:
            return rng.choice(atoms)
        if r < 0.6:
            return [junk(d + 1) for _ in range(rng.randrange(4))]
        keys = ["entities", "roles", "vcardArray", "events", "eventAction", "eventDate", "country", "name",
                "cidr0_cidrs", "startAddress", "endAddress", "ldhName", "nameservers", "status", "services"]
        return {rng.choice(keys): junk(d + 1) for _ in range(rng.randrange(5))}
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        obj = junk()
        if isinstance(obj, dict):
            rdap.read_ip(obj, "https://rdap.example.net/")
            rdap.read_domain(obj)
        try:
            rdap.parse_bootstrap(obj, rng.choice(["ipv4", "ipv6", "dns"]), False)
        except rdap.RdapError:
            pass


# ================================================================ fix round
def test_m1_cut_plan_equals_run_per_stage(env, monkeypatch):
    forbid_net(monkeypatch)
    args = ["endpoints", "lookup", "https://two.example.net", "https://chat.example.net", "--max-requests", "6"]
    doc = json.loads(invoke(env["tmp"], *args, "--plan-only", "--json").stdout)
    plan = {s["name"]: (s["requests_min"], s["requests_max"]) for s in doc["targets"][0]["stages"]}
    assert all(lo == 0 for lo, _ in plan.values()) and sum(hi for _, hi in plan.values()) == 6
    # v0.43.2 (A7, review M4): no domain request fits, so no dns.json either; its request goes to an address
    assert plan["rdap ip"][1] == 2 and plan["rdap domain"][1] == 0 and plan["rdap bootstrap"][1] == 2
    net = Net()
    r = invoke(env["tmp"], *args, "--json", net=net, monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output             # v0.47.0 (recorded exception): a cut alone exits 0 (was 1)
    paths = net.rdap()
    sent = {"rdap bootstrap": sum(p.endswith(".json") for p in paths), "dns": len(env["resolved"]),
            "rdap ip": sum("/ip/" in p for p in paths), "rdap domain": sum("/domain/" in p for p in paths)}
    assert all(sent[k] <= plan[k][1] for k in plan), (sent, plan)
    run = json.loads(r.stdout)
    assert [h["host"] for h in run["hosts"]] == ["two.example.net", "chat.example.net"]     # the run went on
    assert "spent" in run["stopped"] and sent["dns"] == 2


def test_m2_bootstrap_copies_keyed_by_url(env, monkeypatch):
    run_lookup(["chat.example.net"], Net())
    rows = hstore.read()["bootstrap"]
    assert set(rows) == {ORIGIN + "/rdap/ipv4.json", ORIGIN + "/rdap/dns.json"}
    assert all(isinstance(r["services"], list) and r["services"] for r in rows.values())
    assert "body" not in next(iter(rows.values()))
    forbid_net(monkeypatch)
    plan = lambda: stage_map(json.loads(invoke(env["tmp"], "endpoints", "lookup", "https://chat.example.net",  # noqa
                                               "--plan-only", "--json").stdout))[0]["rdap bootstrap"]
    assert plan()[1] == 1                                   # the stub's own copies (ipv6.json not fetched yet)
    monkeypatch.delenv(hostinfo.BOOTSTRAP_ENV)
    # a real run never uses the stub's copies (v0.43.2 A7: dns.json is not planned, the domain row is still fresh)
    assert plan()[1] == 2
    monkeypatch.setenv(hostinfo.BOOTSTRAP_ENV, "http://127.0.0.1:9432/rdap/")
    assert plan()[1] == 2                                   # nor another stub's


def test_m3_429_rule_applies_to_redirect_hops(env, monkeypatch):
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, json.dumps({"mix.example.com": ["203.0.113.9", "192.0.2.10"]}))
    inner = Net("rdap-redirect")

    def net(method, url, headers, body, **kw):
        if "/rir-b/ip/" in url:
            inner.log.append((method, url, "x", {}))
            return 429, {}, {"errorCode": 429}
        return inner(method, url, headers, body, **kw)
    run = run_lookup(["mix.example.com"], net)
    paths = inner.rdap()
    assert "/rdap/rir-b/ip/203.0.113.9" in paths and "/rdap/rir-a/ip/192.0.2.10" in paths
    assert "/rdap/rir-b/ip/192.0.2.10" not in paths                  # the hop to a registry that answered 429
    assert run.failed and "429" in run.hosts[0]["note"]


def test_m5_test_variables_warned_once_and_named_by_doctor(env, monkeypatch):
    monkeypatch.delenv(hostinfo.QUIET_ENV, raising=False)
    r = invoke(env["tmp"], "endpoints", "lookup", "https://chat.example.net", net=Net(), monkeypatch=monkeypatch)
    lines = [ln for ln in r.stderr.splitlines() if hostinfo.OVERRIDE_ENV in ln]
    assert len(lines) == 1 and hostinfo.BOOTSTRAP_ENV in lines[0] and "tests and trials only" in lines[0]
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    p = invoke(env["tmp"], "probe", "https://api.example.com/v1", "--model", "m", "--intensity", "2", "--plan-only")
    assert sum(hostinfo.OVERRIDE_ENV in ln for ln in p.stderr.splitlines()) == 1
    d = invoke(env["tmp"], "doctor").stdout
    assert f"set: {hostinfo.OVERRIDE_ENV}" in d and f"set: {hostinfo.BOOTSTRAP_ENV}" in d
    monkeypatch.setenv(hostinfo.QUIET_ENV, "1")
    q = invoke(env["tmp"], "endpoints", "lookup", "https://chat.example.net", "--plan-only")
    assert hostinfo.OVERRIDE_ENV not in q.stderr


# ================================================================ fix after a real run (F1-F3, 2026-11-29)
STREET, CITY, POSTCODE = "77 Synthetic Avenue", "Testville", "Z9Z 9Z9"     # SYNTHETIC; never stored or printed


def _card(*props, kind="org"):
    return ["vcard", [["version", {}, "text", "4.0"], ["fn", {}, "text", "Example Holder Inc."],
                      *([["kind", {}, "text", kind]] if kind else []), *props]]


def _arin_ip(adr, *, role="registrant", kind="org", country=None) -> dict:
    """An ARIN-shaped `ip network` object (RFC 9083, jCard RFC 7095): no top-level country unless given."""
    obj = {"objectClassName": "ip network", "handle": "NET-192-0-2-0-1", "startAddress": "192.0.2.0",
           "endAddress": "192.0.2.255", "ipVersion": "v4", "name": "EXAMPLE-ARIN",
           "entities": [{"objectClassName": "entity", "handle": "EXH-1", "roles": [role],
                         "vcardArray": _card(adr, kind=kind)},
                        {"objectClassName": "entity", "handle": "P-1", "roles": ["technical"],
                         "vcardArray": _card(["adr", {"cc": "DE"}, "text", ["", "", STREET, CITY, "", POSTCODE,
                                                                         "Germany"]], kind="individual")}]}
    if country is not None:
        obj["country"] = country
    return obj


ADR_FULL = ["", "", STREET, CITY, "VA", POSTCODE]


@pytest.mark.parametrize("adr,kw,want", [
    (["adr", {"cc": "us"}, "text", [*ADR_FULL, "United States"]], {}, ("US", "holder")),
    (["adr", {}, "text", [*ADR_FULL, "Canada"]], {}, ("CA", "holder")),
    (["adr", {}, "text", [*ADR_FULL, "UNITED  STATES"]], {}, ("US", "holder")),
    (["adr", {"label": f"{STREET}\n{CITY}\nON\n{POSTCODE}\nCanada"}, "text", ["", "", "", "", "", "", ""]], {},
     ("CA", "holder")),                                                      # ARIN: the address only in `label`
    (["adr", {}, "text", [*ADR_FULL, "Atlantis"]], {}, (None, None)),       # unknown name: null
    (["adr", {"label": STREET}, "text", ["", "", STREET, "", "", "", ""]], {}, (None, None)),
    (["adr", {}, "text", [*ADR_FULL, "Canada"]], {"country": "NL"}, ("NL", "network")),      # RIPE: the network's
    (["adr", {}, "text", [*ADR_FULL, "Canada"]], {"kind": "individual"}, (None, None)),      # a person: never read
    (["adr", {}, "text", [*ADR_FULL, "Canada"]], {"role": "technical"}, (None, None)),       # not the registrant
    (["adr", {"cc": "usa"}, "text", [*ADR_FULL, "Canada"]], {}, ("CA", "holder")),           # bad cc: the name
])
def test_f1_country_from_the_holders_adr(adr, kw, want):
    r = rdap.read_ip(_arin_ip(adr, **kw), "https://rdap.example.net/registry/")
    assert (r["country"], r["country_source"]) == want
    blob = json.dumps(r)
    # v0.47.0: the holder's city/region are read; never the street or postcode, and never
    # any part of another entity's address
    assert not any(x in blob for x in (STREET, POSTCODE) + (() if r["holder"] else (CITY, "VA")))


def test_f1_arin_reply_end_to_end_keeps_only_the_country(env, monkeypatch):
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, json.dumps({"arin.example.com": ["192.0.2.10"],
                                                          "ripe.example.com": ["2001:db8::5"]}))
    inner = Net()

    def net(method, url, headers, body, **kw):
        if "/ip/192.0.2.10" in url:
            inner.log.append((method, url, "x", {}))
            adr = ["adr", {"label": f"{STREET}\n{CITY}\nVA\n{POSTCODE}\nUnited States"}, "text",
                   ["", "", STREET, CITY, "VA", POSTCODE, "United States"]]
            return 200, {}, _arin_ip(adr)
        return inner(method, url, headers, body, **kw)
    user_endpoints(env["home"], ("arin", "https://arin.example.com/v1", "US"))
    run = run_lookup(["arin.example.com", "ripe.example.com"], net)
    assert not run.failed
    k = hstore.read()
    a, b = k["ip_rdap"]["192.0.2.10"], k["ip_rdap"]["2001:db8::5"]
    assert (a["country"], a["country_source"]) == ("US", "holder")
    assert (b["country"], b["country_source"]) == ("NL", "network")
    raw = store_bytes(env["home"])
    assert not any(x.encode() in raw for x in (STREET, POSTCODE, *PERSON))       # v0.47.0: the holder's CITY is kept
    t = invoke(env["tmp"], "endpoints", "show", "arin").stdout
    j = invoke(env["tmp"], "endpoints", "show", "arin", "--json").stdout
    lst = invoke(env["tmp"], "endpoints").stdout
    for out in (t, j, lst):
        assert not any(x in out for x in (STREET, POSTCODE, *PERSON))
    assert CITY in t and CITY not in lst            # v0.47.0: show prints the holder's city
    assert "US (" in t and "holder" in t and "same as the listed region" in t
    det = json.loads(j)["details"]
    assert det["countries"] == ["US"] and det["addresses"][0]["rdap"]["country_source"] == "holder"
    assert next(ln for ln in lst.splitlines() if ln.startswith("arin ")).endswith("  US")


def test_f1_old_store_without_the_column_is_upgraded(env):
    import sqlite3
    p = env["home"] / hstore.FILE
    con = sqlite3.connect(p)
    con.executescript(hstore.SCHEMA.replace(" country_source TEXT,", ""))
    con.execute("INSERT INTO ip_rdap(address, country, result) VALUES ('192.0.2.99', 'US', 'ok')")
    con.commit()
    con.close()
    assert "country_source" not in hstore.read()["ip_rdap"]["192.0.2.99"] or \
        hstore.read()["ip_rdap"]["192.0.2.99"]["country_source"] is None
    run_lookup(["chat.example.net"], Net())
    k = hstore.read()
    assert k["ip_rdap"]["192.0.2.10"]["country_source"] == "network" and k["ip_rdap"]["192.0.2.99"]["country"] == "US"


def test_f2_cut_hands_hops_out_last():
    """A real run: two 3-label hosts, cap 12 = bootstrap 3, dns 2, then one address and one domain per host before
    the other addresses, hops last."""
    hosts = ["api.openai.example", "api.mistral.example"]
    sp = hostinfo.spans(hosts, {}, refresh=False, now=hostinfo.now_iso(), base=hostinfo.BOOTSTRAP_URL)
    tiers = hostinfo.tiers(hosts, {}, refresh=False, now=hostinfo.now_iso(), base=hostinfo.BOOTSTRAP_URL)
    assert {k: sum(v) for k, v in tiers.items()} == {k: hi for k, (_, hi) in sp.items()}
    stages, note = hostinfo.capped(sp, 12, tiers)
    got = {s.name: s.requests_max for s in stages}
    assert got == {"rdap bootstrap": 3, "dns": 2, "rdap ip": 5, "rdap domain": 2} and note
    full, none = hostinfo.capped(sp, 2000, tiers)
    assert {s.name: s.requests_max for s in full} == {k: hi for k, (_, hi) in sp.items()} and none is None


def test_f2_two_hosts_four_addresses_cap_12_asks_each_domain(env, monkeypatch):
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, json.dumps({"one.example.com": ["192.0.2.10", "192.0.2.11"],
                                                          "two.example.net": ["198.51.100.5", "198.51.100.6"]}))
    forbid_net(monkeypatch)
    args = ["endpoints", "lookup", "https://one.example.com", "https://two.example.net", "--max-requests", "12"]
    doc = json.loads(invoke(env["tmp"], *args, "--plan-only", "--json").stdout)
    plan = {s["name"]: (s["requests_min"], s["requests_max"]) for s in doc["targets"][0]["stages"]}
    assert sum(hi for _, hi in plan.values()) == 12 and plan["rdap domain"][1] >= 2 and plan["rdap ip"][1] >= 4
    net = Net()
    r = invoke(env["tmp"], *args, "--json", net=net, monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    paths = net.rdap()
    sent = {"rdap bootstrap": sum(p.endswith(".json") for p in paths), "dns": len(env["resolved"]),
            "rdap ip": sum("/ip/" in p for p in paths), "rdap domain": sum("/domain/" in p for p in paths)}
    assert all(sent[k] <= plan[k][1] for k in plan), (sent, plan)
    assert sent["rdap domain"] == 2 and sent["rdap ip"] == 4
    k = hstore.read()
    assert k["domain_rdap"]["example.com"]["result"] == "ok" and k["domain_rdap"]["example.net"]["result"] == "ok"


def test_f3_registry_is_the_one_that_answered(env):
    run_lookup(["redir.example.com"], Net("rdap-redirect"))
    a = hstore.read()["ip_rdap"]["192.0.2.10"]
    assert a["registry"] == "127.0.0.1/rdap/rir-b" and a["name"] == "EXAMPLE-NET-B-TRANSFERRED"


@pytest.mark.parametrize("url,addr,cc", [("https://198.51.100.7/v1", "198.51.100.7", "CN"),
                                         ("https://[2001:db8::5]/v1", "2001:db8::5", "NL")])
def test_literal_host_gets_a_host_row(env, monkeypatch, url, addr, cc):
    user_endpoints(env["home"], ("lit", url, None))
    r = invoke(env["tmp"], "endpoints", "lookup", url, net=Net(), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    assert env["resolved"] == []                                   # no DNS for a literal
    h = hstore.read()["host_lookup"][addr]
    assert h["addresses"] == [{"address": addr, "class": "public", "result": "ok"}]
    s = invoke(env["tmp"], "endpoints", "show", "lit")
    assert "not looked up yet" not in s.stdout and f"measured region: {cc}" in s.stdout
    assert json.loads(invoke(env["tmp"], "endpoints", "show", url, "--json").stdout)["details"]["countries"] == [cc]
    lst = invoke(env["tmp"], "endpoints").stdout
    assert next(ln for ln in lst.splitlines() if ln.startswith("lit ")).endswith(f"  {cc}")
    j = next(e for e in json.loads(invoke(env["tmp"], "endpoints", "--json").stdout) if e["name"] == "lit")
    assert j["measured"]["countries"] == [cc]
