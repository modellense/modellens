# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.69.1: REST `/probe` and `ModelLens.probe`/`drift`/`drift_many` without `api_key` take
their key from `mll keys`' rule, as the CLI. Fake transports only; no network; made-up keys."""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from modellens import api as api_mod
from modellens import hooks, keys
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence as E

from test_v0680_one_key_rule import (ANT, GENERIC, LOOP, MODEL, OAI, OPENAI, PRIV, REMOTE, Rec, env, keyed_ev,  # noqa: F401
                                     save)

ANTHROPIC = "https://api.anthropic.com"
QUICK = {"guardrails": False}


def lib_probe(lens, url, t, monkeypatch, **kw):
    lens.probe(url, MODEL, "openai", transport=t, **QUICK, **kw)


def rest_probe(lens, url, t, monkeypatch, **kw):
    monkeypatch.setattr(ep, "requests_transport", t)
    r = TestClient(api_mod.create_app(lens)).post("/probe", json={"base_url": url, "model": MODEL,
                                                                  "api_style": "openai", **QUICK, **kw})
    assert r.status_code == 200, r.text
    return r.json()


PROBES = [lib_probe, rest_probe]


# ---------------------------------------------------------------- AT1, AT2: probe
@pytest.mark.parametrize("do", PROBES)
@pytest.mark.parametrize("url", [REMOTE, LOOP, PRIV])
def test_at1_an_unshaped_key_goes_to_the_named_url(env, monkeypatch, do, url):
    t = Rec()
    do(env[1], url, t, monkeypatch)
    assert t.values() == {GENERIC}


@pytest.mark.parametrize("do", PROBES)
def test_at1_shaped_and_vendor_keys_stay_home(env, monkeypatch, do):
    for name, val in ((keys.ENV, ANT), (keys.ENV, OAI)):
        monkeypatch.setenv(name, val)
        for url in (REMOTE, LOOP):
            t = Rec()
            do(env[1], url, t, monkeypatch)
            assert t.sent and t.values() == set(), url
    monkeypatch.delenv(keys.ENV)
    monkeypatch.setenv("OPENAI_API_KEY", "plainvendorkey0681abcdef")
    for url, want in ((OPENAI, {"plainvendorkey0681abcdef"}), (REMOTE, set())):
        t = Rec()
        do(env[1], url, t, monkeypatch)
        assert t.sent and t.values() == want, url


@pytest.mark.parametrize("do", PROBES)
def test_at2_the_callers_own_key_is_used_as_given(env, monkeypatch, do):
    monkeypatch.setenv(keys.ENV, ANT)
    t = Rec()
    do(env[1], LOOP, t, monkeypatch, api_key="caller-key")
    assert t.values() == {"caller-key"}


# ---------------------------------------------------------------- AT3, AT4: drift
def lib_drift(lens, p, t, **kw):
    lens.drift(p.id, transport=t, **kw)


def many(lens, ps, t, parallel=1, **kw):
    lens.drift_many([p.id for p in ps], transport=t, host_interval=0, parallel=parallel, **kw)


class ByHost(Rec):
    def __call__(self, method, url, headers, body, **kw):
        out = super().__call__(method, url, headers, body, **kw)
        self.hosts = getattr(self, "hosts", {})
        self.hosts.setdefault(url.split("/")[2], set()).update(
            v.removeprefix("Bearer ") for k, v in headers.items() if k.lower() in ("authorization", "x-api-key"))
        return out


def test_at3_drift_of_a_stored_profile(env, monkeypatch):
    _, lens = env
    for url, want in ((LOOP, set()), (PRIV, set()), (REMOTE, {GENERIC})):
        t = Rec()
        lib_drift(lens, save(lens, url), t)
        assert t.sent and t.values() == want, url
    keys.bind(LOOP)
    t = Rec()
    lib_drift(lens, save(lens, LOOP), t)
    assert t.values() == {GENERIC}
    t = Rec()
    lib_drift(lens, save(lens, PRIV), t, api_key="caller-key")
    assert t.values() == {"caller-key"}
    monkeypatch.setenv(keys.ENV, ANT)
    t = Rec()
    lib_drift(lens, save(lens, REMOTE), t)
    assert t.values() == set()


@pytest.mark.parametrize("ev", [
    [E(field="deployment.available_models", value=[MODEL], confidence=0.4, source="aimap:scan")],
    keyed_ev() + [E(field="deployment.auth_header_used", value="none", confidence=1.0, source="endpoint:auth")],
    [E(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")]])
def test_at3_profiles_that_never_get_a_key(env, ev):
    _, lens = env
    t = Rec()
    lib_drift(lens, save(lens, REMOTE, ev), t)
    assert t.values() == set()


@pytest.mark.parametrize("parallel", [1, 4])
def test_at4_drift_many_over_several_origins(env, parallel):
    _, lens = env
    a, b = save(lens, "https://a.example/v1"), save(lens, "https://b.example/v1")
    same = save(lens, "https://a.example/other/v1")
    t = ByHost()
    many(lens, [a, b], t, parallel)
    assert t.sent and t.values() == set()
    t = ByHost()
    many(lens, [a, same], t, parallel)
    assert t.values() == {GENERIC}
    keys.bind("https://b.example")
    t = ByHost()
    many(lens, [a, b], t, parallel)
    assert t.hosts == {"a.example": set(), "b.example": {GENERIC}}


# ---------------------------------------------------------------- AT5: the plan says the same
def creds(call):
    tok = hooks.PLAN_ONLY.set(True)
    try:
        with pytest.raises(hooks.PlanOnly) as exc:
            call()
    finally:
        hooks.PLAN_ONLY.reset(tok)
    return [t["credentials"] for t in exc.value.record["targets"]]


def test_at5_plans_agree(env, monkeypatch):
    _, lens = env
    no = {"sent": False, "reason": ep.NOT_BOUND_REASON}
    local, remote, other = save(lens, LOOP), save(lens, REMOTE), save(lens, "https://b.example/v1")
    t = Rec()
    assert creds(lambda: lib_drift(lens, local, t)) == [no]
    assert creds(lambda: lib_drift(lens, remote, t))[0]["sent"] is True
    assert creds(lambda: many(lens, [remote, other], t)) == [no, no]
    assert creds(lambda: lib_probe(lens, REMOTE, t, None))[0]["sent"] is True
    monkeypatch.setenv(keys.ENV, ANT)
    assert creds(lambda: lib_probe(lens, REMOTE, t, None)) == [no]
    assert rest_probe(lens, REMOTE, t, monkeypatch, plan_only=True)["targets"][0]["credentials"] == no
    assert t.sent == []


# ---------------------------------------------------------------- AT6: a withheld key is said
def test_at6_key_note(env, monkeypatch):
    _, lens = env
    assert "key_note" not in rest_probe(lens, REMOTE, Rec(), monkeypatch)["probe"]
    monkeypatch.setenv(keys.ENV, ANT)
    note = rest_probe(lens, REMOTE, Rec(), monkeypatch)["probe"]["key_note"]
    assert "MODELLENS_API_KEY is not sent" in note and "x.example.com" in note and "bbbb" not in note
    said = []
    lib_probe(lens, REMOTE, Rec(), monkeypatch, note=said.append)
    assert said.count(note) == 1
    assert "key_note" not in rest_probe(lens, REMOTE, Rec(), monkeypatch, api_key="caller-key")["probe"]
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: (401, {}, {"error": {"message": "no key"}}))
    r = TestClient(api_mod.create_app(lens)).post("/probe", json={"base_url": REMOTE, "model": MODEL, **QUICK})
    assert r.status_code == 502 and "MODELLENS_API_KEY is not sent" in r.text and "bbbb" not in r.text
    monkeypatch.delenv(keys.ENV)
    r = TestClient(api_mod.create_app(lens)).post("/probe", json={"base_url": REMOTE, "model": MODEL, **QUICK})
    assert r.status_code == 502 and "not sent" not in r.text


@pytest.mark.parametrize("parallel", [1, 4])
def test_m1_several_prepared_targets(env, parallel):
    _, lens = env
    prep = lambda u, **kw: lens.prepare_probe(u, MODEL, "openai", guardrails=False, **kw)  # noqa: E731
    t = Rec()
    with pytest.raises(ValueError, match="several hosts") as exc:
        lens.probe_many([prep("https://a.example/v1"), prep("https://b.example/v1")], transport=t, parallel=parallel)
    assert t.sent == [] and GENERIC not in str(exc.value)
    for preps in ([prep("https://a.example/v1"), prep("https://a.example/v1x")],
                  [prep("https://a.example/v1", api_key=GENERIC), prep("https://b.example/v1", api_key=GENERIC)]):
        t = Rec()
        lens.probe_many(preps, transport=t, parallel=parallel)
        assert t.values() == {GENERIC}
    keys.bind("https://b.example")
    t = ByHost()
    lens.probe_many([prep("https://a.example/v1", explicit=False), prep("https://b.example/v1", explicit=False)],
                    transport=t, parallel=parallel)
    assert t.hosts == {"a.example": set(), "b.example": {GENERIC}}


@pytest.mark.parametrize("status", [401, 404, 410, 500])
def test_m2_a_repeated_key_is_never_shown(env, monkeypatch, status):
    _, lens = env
    plain = "plainvendorkey0681abcdef"

    def echo(method, url, headers, body, **kw):
        return status, {}, {"error": {"message": f"bad {headers.get('authorization')}", "code": "model_not_found"}}
    monkeypatch.setattr(ep, "requests_transport", echo)
    c = TestClient(api_mod.create_app(lens))
    monkeypatch.setenv("OPENAI_API_KEY", plain)
    for url, extra, secret in ((OPENAI, {}, plain), (REMOTE, {}, GENERIC), (REMOTE, {"api_key": "callerkey0681xyz"},
                                                                          "callerkey0681xyz")):
        r = c.post("/probe", json={"base_url": url, "model": MODEL, **QUICK, **extra})
        assert r.status_code >= 400 and secret not in r.text, r.text
        with pytest.raises(RuntimeError) as exc:
            lens.probe(url, MODEL, "openai", api_key=extra.get("api_key"), transport=echo, **QUICK)
        assert secret not in str(exc.value)


def test_m1_drift_says_why(env, monkeypatch):
    _, lens = env
    p = save(lens, LOOP)
    res = lens.drift(p.id, transport=Rec())
    assert [n for n in res.notes if "mll keys bind http://127.0.0.1:9" in n and "--auth" not in n]
    with pytest.raises(ep.AuthRejected, match="mll keys bind http://127.0.0.1:9"):
        lens.drift(p.id, transport=lambda *a, **k: (401, {}, {"error": {"message": "no key"}}))
    said = []
    many(lens, [p], Rec(), on_note=said.append)
    assert len([s for s in said if "MODELLENS_API_KEY is not sent" in s]) == 1


def test_m3_m6_requests_and_rows(env):
    _, lens = env
    p = save(lens, REMOTE, [E(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")])
    t = Rec()
    lib_drift(lens, p, t)
    assert len(t.sent) == 1                                            # the listing only
    t = ByHost()
    rows = lens.drift_many([save(lens, REMOTE).id, save(lens, LOOP).id, "0" * 12], transport=t, host_interval=0)
    assert t.values() == set() and len(rows) == 3 and [r for r in rows if r.status == "error"][0].pid == "0" * 12


def test_m4_m5_reasons_and_no_note(env, monkeypatch):
    _, lens = env
    monkeypatch.setenv(keys.ENV, ANT)
    for kw in ({"no_key": True}, {"api_style": "ollama"}):
        prep = lens.prepare_probe(REMOTE, MODEL, **{"api_style": "openai", **kw})
        assert prep.key_note is None and prep.key is None
    monkeypatch.delenv(keys.ENV)
    monkeypatch.setenv("OPENAI_API_KEY", OAI)
    assert creds(lambda: lib_probe(lens, REMOTE, Rec(), None)) == [{"sent": False, "reason": ep.NOT_BOUND_REASON}]


# ---------------------------------------------------------------- a web page cannot use the REST server
def test_r6_browser_requests(env, monkeypatch):
    _, lens = env
    t = Rec()
    monkeypatch.setattr(ep, "requests_transport", t)
    body = {"base_url": REMOTE, "model": MODEL, **QUICK}
    c = TestClient(api_mod.create_app(lens, loopback=True), base_url="http://127.0.0.1:8000")
    for h in ({"origin": "https://evil.example"}, {"origin": "null"}, {"origin": "http://127.0.0.1:9999"},
              {"host": "evil.example:8000"}, {"host": "evil.example:8000", "origin": "http://evil.example:8000"}):
        r = c.post("/probe", json=body, headers=h)
        assert r.status_code == 403 and "MODELLENS_TOKEN" in r.text, h
    assert c.get("/models", headers={"host": "evil.example"}).status_code == 403
    assert t.sent == []
    for h in ({}, {"origin": "http://127.0.0.1:8000"}, {"host": "localhost:8000"}, {"host": "[::1]:8000"}):
        assert c.get("/models", headers=h).status_code == 200, h
    assert c.post("/probe", content=api_mod.JSONResponse(body).body).status_code == 200      # `curl -d` keeps working
    lan = TestClient(api_mod.create_app(lens), base_url="http://box.lan:8000")
    assert lan.get("/models").status_code == 200
    assert lan.post("/probe", json=body, headers={"origin": "https://evil.example"}).status_code == 403
    monkeypatch.setenv("MODELLENS_TOKEN", "tok0681")
    c = TestClient(api_mod.create_app(lens, loopback=True), base_url="http://127.0.0.1:8000")
    h = {"origin": "https://evil.example", "host": "proxy.example"}
    assert c.get("/models", headers=h).status_code == 401
    assert c.get("/models", headers={**h, "authorization": "Bearer tok0681"}).status_code == 200


def test_r6_serve_knows_a_loopback_address(env, monkeypatch):
    import uvicorn
    from click.testing import CliRunner

    from modellens import cli
    got = []
    monkeypatch.setattr(api_mod, "create_app", lambda lens, loopback=False: got.append(loopback))
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    for host in ("127.0.0.1", "localhost", "::1", "0.0.0.0", "192.168.1.5"):
        r = CliRunner().invoke(cli.main, ["--db", str(env[0] / "db.sqlite"), "serve", "--host", host])
        assert r.exit_code == 0, r.output
    assert got == [True, True, True, False, False]


# ---------------------------------------------------------------- the scope's `auth`
def test_a1_scope_auth(env):
    from modellens import plugin_api
    _, lens = env
    p, q, fresh = save(lens, PRIV), save(lens, "http://10.0.0.7:8000/v1"), save(lens, PRIV.replace("7.7", "7.8"), [])
    got = lambda x: plugin_api.stored_key(x)  # noqa: E731
    with plugin_api.key_scope([p]):
        assert got(p) is None and "--auth key" in plugin_api.withheld_key_note(p, True)
    with plugin_api.key_scope([p, None], "key"):
        assert got(p) == GENERIC and lens.evaluator_for(p).client.api_key == GENERIC
        assert "without encryption" in plugin_api.withheld_key_note(p, True)
    assert got(p) is None
    for inner in ("auto", "key"):
        with plugin_api.key_scope([p], "anonymous"), plugin_api.key_scope([p], inner):
            assert got(p) is None
    with plugin_api.key_scope([p, save(lens, REMOTE)]):
        note = plugin_api.withheld_key_note(p, True)
        assert "several hosts" in note and "--auth key" not in note
    b = save(lens, REMOTE.replace("https://", "https://b."))
    with pytest.raises(ValueError, match="several hosts"):
        with plugin_api.key_scope([save(lens, REMOTE), b], "key"):
            pass
    for bad in ([p, q], [fresh]):
        with pytest.raises(ValueError, match="nothing was sent"):
            with plugin_api.key_scope(bad, "key"):
                pass
        assert got(p) is None and keys.SCOPE_AUTH.get() == "auto" and keys.ONE_TARGET.get()
    r = save(lens, REMOTE)
    with plugin_api.key_scope([r], "anonymous"):
        assert got(r) is None and plugin_api.withheld_key_note(r, True) is None
    with pytest.raises(ValueError, match="auth is one of"):
        with plugin_api.key_scope([r], "KEY"):
            pass


@pytest.mark.parametrize("host,private", [("gpubox:8000", True), ("gpubox.local", True), ("nas.lan:81", True),
                                          ("100.64.1.2:8000", True), ("10.7", True), ("127.1", True), ("0x7f.0.0.1", True),
                                          ("192.168.7.7.", True), ("[::ffff:100.64.1.2]", True), ("cafe.de", False), ("8.8", False), ("[fd00::1]:80", True), ("100.128.0.1", False),
                                          ("api.example.com", False)])
def test_n1_lan_names_are_asked_for(env, host, private):
    _, lens = env
    p = save(lens, f"http://{host}/v1")
    assert (keys.pick_stored(p) is None) is private
    assert keys.pick_stored(p, auth_key=True).key == GENERIC
    note = keys.withheld_note(p)
    assert ("--auth key" in note) if private else note is None
    q = save(lens, f"https://{host.split(':')[0] if host[0] != '[' else 'x.lan'}/v1")
    assert keys.pick_stored(q) is not None                              # https names: unchanged
