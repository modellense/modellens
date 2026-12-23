# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.68.0: evaluate, route suggest and the evaluators plugins use take their key from
the one rule of drift and chat (`keys.pick_stored`, `keys.pick`). Fake transports only; no network."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, keys, plugin_api
from modellens.detectors import endpoint as ep
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI

GENERIC = "sk-v0680-generic-0123456789abcdef"
ANT = "sk-ant-api03-" + "b" * 40
OAI = "sk-proj-" + "c" * 40
MODEL = "acme/model-x"
LOOP, PRIV, REMOTE = "http://127.0.0.1:9/v1", "http://192.168.7.7:8000/v1", "https://x.example.com/v1"
OPENAI, ROUTER = "https://api.openai.com/v1", "https://openrouter.ai/api/v1"
HEADERS = {"authorization", "x-api-key", "x-goog-api-key"}
E = Evidence


def keyed_ev():
    return [E(field="identity.name", value=MODEL, confidence=0.9, source="endpoint:response.model"),
            E(field="deployment.models_endpoint", value=True, confidence=0.9, source="endpoint:GET /models"),
            E(field="deployment.listing_shape", value="openrouter", confidence=0.9, source="listing:openrouter")]


class Rec:
    def __init__(self):
        self.inner, self.sent = FakeAPI(served=MODEL), []

    def __call__(self, method, url, headers, body, **kw):
        self.sent.append({k.lower(): v for k, v in (headers or {}).items() if k.lower() in HEADERS})
        if method == "GET":
            return 404, {}, {"error": {"message": "nope"}}
        return self.inner(method, url, headers, body)

    def values(self):
        return {v.removeprefix("Bearer ") for h in self.sent for v in h.values()}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    for v in [keys.ENV] + [v for v, _ in keys.VARS]:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv(keys.ENV, GENERIC)
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield tmp_path, lens
    lens.close()


def save(lens, url, ev=None):
    return lens.store.save(build_profile(Target(kind="endpoint", location=url, model_hint=MODEL, api_style="openai"),
                                         keyed_ev() if ev is None else ev))


def do_evaluate(lens, p, t, **kw):
    lens.evaluate(p.id, "arith-smoke", max_tokens=16, limit=2, transport=t)


def do_guardrails(lens, p, t, **kw):
    lens.evaluate(p.id, "arith-smoke", max_tokens=16, limit=1, guardrails=True, transport=t)


def do_evaluator(lens, p, t, **kw):                    # what plugins send through
    lens.evaluator_for(p, t).generate(["2+2?"], 16, 0.0, None)


def do_route(lens, p, t, **kw):
    lens.route_suggest(p.id, refresh=True, transport=t, **kw)


ALL = [do_evaluate, do_guardrails, do_evaluator, do_route]


# ---------------------------------------------------------------- AT1
@pytest.mark.parametrize("do", ALL)
@pytest.mark.parametrize("url", [LOOP, PRIV])
def test_at1_local_profile_gets_the_key_only_when_bound(env, monkeypatch, do, url):
    _, lens = env
    p = save(lens, url)
    t = Rec()
    do(lens, p, t)
    assert t.sent and t.values() == set()
    if url == PRIV:
        with pytest.raises(ValueError, match="https only"):
            keys.bind(url)                             # plain http to a private address: --auth key is the way
        url = PRIV.replace("http:", "https:")
        p = save(lens, url)
    keys.bind(url)
    t = Rec()
    do(lens, p, t)
    assert t.sent and all(t.sent) and t.values() == {GENERIC}


@pytest.mark.parametrize("do", ALL)
def test_at1_remote_measured_profile_still_gets_it(env, do):
    _, lens = env
    t = Rec()
    do(lens, save(lens, REMOTE), t)
    assert t.sent and all(t.sent) and t.values() == {GENERIC}


def test_at1_never_measured_with_a_key_gets_none(env):
    _, lens = env
    p = save(lens, REMOTE, [E(field="deployment.available_models", value=[MODEL], confidence=0.4, source="aimap:scan")])
    t = Rec()
    do_evaluate(lens, p, t)
    assert t.sent and t.values() == set()


# ---------------------------------------------------------------- AT2
@pytest.mark.parametrize("do", ALL)
def test_at2_vendor_keys_stay_with_their_vendor(env, monkeypatch, do):
    _, lens = env
    monkeypatch.setenv(keys.ENV, ANT)
    monkeypatch.setenv("OPENAI_API_KEY", OAI)
    for url, want in ((ROUTER, set()), (REMOTE, set()), (LOOP, set()), (OPENAI, {OAI})):
        t = Rec()
        do(lens, save(lens, url), t)
        assert t.sent and t.values() == want, url


@pytest.mark.parametrize("url", [LOOP, PRIV])
def test_at2_auth_key_and_anonymous(env, url):
    _, lens = env
    p = save(lens, url)
    calls = (lambda t, a: lens.evaluate(p.id, "arith-smoke", limit=1, transport=t, auth=a),
             lambda t, a: lens.route_suggest(p.id, refresh=True, transport=t, auth=a))
    for call in calls:
        t = Rec()
        call(t, "key")
        assert t.values() == {GENERIC}
        keys.bind(LOOP)
        t = Rec()
        call(t, "anonymous")
        assert t.sent and t.values() == set()
        keys.unbind(LOOP)


def test_at2_auth_key_without_a_key_refuses(env, monkeypatch):
    tmp, lens = env
    monkeypatch.setenv(keys.ENV, ANT)
    pid = save(lens, REMOTE).id
    for cmd in cmds(pid):
        r = CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *cmd, "--auth", "key"])
        assert r.exit_code == 2 and "nothing was sent" in r.output and ANT not in r.output, r.output


# ---------------------------------------------------------------- B2: one command, several stored profiles
def test_b2_scope_follows_the_sweep_rule(env):
    _, lens = env
    a, b = save(lens, "https://a.example/v1"), save(lens, "https://b.example/v1")
    same = save(lens, "https://a.example/other/v1")
    imported = save(lens, "https://c.example/v1", [E(field="deployment.available_models", value=[MODEL], confidence=0.4,
                                                     source="aimap:scan")])

    def got(*ps):
        with plugin_api.key_scope(ps):
            keys_ = [plugin_api.stored_key(p) for p in ps]
            assert [lens.evaluator_for(p).client.api_key for p in ps] == keys_
            return keys_
    assert got(a, b) == [None, None]
    assert got(a, same) == [GENERIC, GENERIC] and got(a, imported) == [GENERIC, None]
    keys.bind("https://b.example")
    assert got(a, b) == [None, GENERIC]
    assert plugin_api.stored_key(a) == GENERIC                       # outside the scope again


# ---------------------------------------------------------------- M3: a withheld key is said
def test_m3_withheld_note(env, monkeypatch):
    _, lens = env
    imported = save(lens, "https://c.example/v1", [E(field="deployment.available_models", value=[MODEL], confidence=0.4,
                                                     source="aimap:scan")])
    note = plugin_api.withheld_key_note
    assert note(save(lens, REMOTE)) is None and note(imported) is None and note(None) is None
    assert "mll keys bind http://127.0.0.1:9" in note(save(lens, LOOP)) and "--auth" not in note(save(lens, LOOP))
    assert "bind" not in note(save(lens, PRIV))
    assert ep.credential_origin("https://c.example/v1", "openai", None, profile=imported)["reason"] == \
        ep.IMPORTED_PROFILE_REASON
    monkeypatch.setenv(keys.ENV, ANT)
    assert "looks like a anthropic key" in note(save(lens, ROUTER)) and ANT not in note(save(lens, ROUTER))


# ---------------------------------------------------------------- AT4
def test_at4_a_callers_own_key_is_used_as_given(env):
    _, lens = env
    p = save(lens, LOOP)
    for do in (do_route,):
        t = Rec()
        do(lens, p, t, api_key="caller-key")
        assert t.values() == {"caller-key"}


def cmds(pid):
    return (["evaluate", pid, "--limit", "1"], ["route", "suggest", pid, "--refresh"])


def test_at4_the_plan_says_what_is_sent(env):
    tmp, lens = env

    def creds(pid, cmd):
        r = CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *cmd, "--plan-only", "--json"])
        assert r.exit_code == 0, r.output
        return json.loads(r.stdout)["targets"][0]["credentials"], r.stderr
    local, remote = save(lens, LOOP).id, save(lens, REMOTE).id
    for cmd in cmds(local):
        c, err = creds(local, cmd)
        assert c == {"sent": False, "reason": ep.NOT_BOUND_REASON}, cmd
        assert "mll keys bind http://127.0.0.1:9" in err and "--auth key" in err, cmd        # K5
    for cmd in cmds(remote):
        c, err = creds(remote, cmd)
        assert c["sent"] is True and c["host"] == "x.example.com" and "mll keys bind" not in err, cmd
    keys.bind("http://127.0.0.1:9")
    for cmd in cmds(local):
        c, err = creds(local, cmd)
        assert c["sent"] is True and c["port"] == 9 and "mll keys bind" not in err, cmd


def test_at4_no_key_set_keeps_its_reason(env, monkeypatch):
    tmp, lens = env
    monkeypatch.delenv(keys.ENV)
    pid = save(lens, LOOP).id
    for cmd in cmds(pid):
        r = CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *cmd, "--plan-only", "--json"])
        assert json.loads(r.stdout)["targets"][0]["credentials"] == {"sent": False, "reason": "no key set"}
        assert "mll keys" not in r.stderr


def test_k3_plugin_api_stored_key(env):
    _, lens = env
    assert plugin_api.stored_key(save(lens, LOOP)) is None
    assert plugin_api.stored_key(save(lens, REMOTE)) == GENERIC
    assert plugin_api.stored_key(None) is None


def echo(method, url, headers, body, **kw):
    return 401, {}, {"error": {"message": f"bad key {headers.get('authorization')}\x1b[31m"}}


def test_w1_an_echoed_key_is_never_printed(env, monkeypatch):
    tmp, lens = env
    plain = "plainvendorkey0680abcdef"                                       # no known shape
    monkeypatch.setenv("OPENAI_API_KEY", plain)
    p = save(lens, "https://api.openai.com/v1")
    with pytest.raises(ValueError, match="HTTP 401") as exc:
        lens.evaluate(p.id, "arith-smoke", max_tokens=16, limit=1, transport=echo)
    assert "bad key" in str(exc.value) and plain not in str(exc.value) and "\x1b" not in str(exc.value)
    from starlette.testclient import TestClient

    from modellens import api as api_mod
    from modellens.evals import evaluators
    monkeypatch.setattr(evaluators, "DEFAULT_TRANSPORT", echo)
    r = TestClient(api_mod.create_app(lens)).post(f"/models/{p.id}/evaluate", json={"suite": "arith-smoke", "limit": 1})
    assert r.status_code == 400 and "HTTP 401" in r.text and plain not in r.text


def test_w5_a_profile_that_never_gets_a_key_is_not_told_to_bind(env):
    _, lens = env
    p = save(lens, "https://y.example.com/v1", keyed_ev() + [
        E(field="deployment.auth_header_used", value="none", confidence=1.0, source="endpoint:auth")])
    assert keys.never_keyed(p)
    with pytest.raises(ValueError, match="never gets a key") as exc:
        lens.evaluate(p.id, "arith-smoke", limit=1, transport=Rec(), auth="key")
    assert "keys bind" not in str(exc.value)
