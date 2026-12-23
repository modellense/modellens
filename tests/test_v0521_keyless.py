# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.52.1: no key to a profile first probed without one. Loopback stubs in
process only; no network."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, drift, hooks
from modellens.detectors import endpoint as ep
from modellens.refine import build_profile, rebuild
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parent.parent
KEY = "sk-v0521-0123456789abcdefghij"
BASE = "http://127.0.0.1:9"
URL = BASE + "/v1"
MODEL = "qwen2.5-0.5b-instruct"
REASON = "this profile was first probed without a key"


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    """A test_server stub in process (headers passed through, so keyless-chat can tell a keyed request)."""

    def __init__(self, mode="keyless-chat", base=BASE):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode, max_requests=1000))
        self.log: list[tuple] = []
        self.base = base

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {}), body))
        assert url.startswith(self.base), url
        r = self.c.request(method, url[len(self.base):], json=body, headers=dict(headers or {}))
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.json()

    def keyed(self):
        return [h for _, _, h, _ in self.log if {k.lower() for k in h} & {"authorization", "x-api-key",
                                                                         "x-goog-api-key"}]


class Rec:
    """Any transport, with every request's headers recorded."""

    def __init__(self, inner):
        self.inner, self.log = inner, []

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {})))
        return self.inner(method, url, headers, body)

    def keyed(self):
        return [h for _, _, h in self.log if {k.lower() for k in h} & {"authorization", "x-api-key"}]


E = Evidence


def e7d8_evidence(model=MODEL):
    """A profile seen in use: keyless recon plus keyed-stage items from a later keyed drift."""
    return [E(field="deployment.available_models", value=[model], confidence=0.9, source="keyless:GET /models"),
            E(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon"),
            E(field="deployment.auth", value="public listing", confidence=0.8, source="keyless:auth"),
            E(field="deployment.models_endpoint", value=True, confidence=0.9, source="endpoint:GET /models"),
            E(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
              source="endpoint:sampling_control"),
            E(field="identity.name", value=model, confidence=0.9, source="endpoint:response.model"),
            E(field="deployment.token_fingerprint", value=27, confidence=0.9, source="endpoint:usage.prompt_tokens"),
            E(field="deployment.server", value="stub", confidence=0.7, source="endpoint:header:server"),
            E(field="deployment.drift_checked_at", value="2026-12-01T00:00:00Z", confidence=1.0,
              source="drift:check"),
            E(field="identity.family", value="qwen", confidence=1.0, source="user")]


def keyed_evidence(model=MODEL):
    return [e for e in e7d8_evidence(model) if not e.source.startswith("keyless:")]


def save(lens, evidence, location=URL, model=MODEL, style="openai"):
    p = build_profile(Target(kind="endpoint", location=location, model_hint=model, api_style=style), evidence)
    return lens.store.save(p)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield tmp_path, lens
    lens.close()


def run(tmp, args, monkeypatch, transport=None):
    if transport is not None:
        monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], catch_exceptions=False)


# ---------------------------------------------------------------- AT1: one rule, one place
def test_at1_keyless_profile_rule(env):
    _, lens = env
    k = save(lens, e7d8_evidence())
    assert ep.keyless_profile(k) is True and drift.keyless_only(k) is True
    keyed = save(lens, keyed_evidence(), location="http://127.0.0.1:10/v1")
    assert ep.keyless_profile(keyed) is False
    none = save(lens, e7d8_evidence() + ep.auth_header_evidence("openai", ep.NO_AUTH),
                location="http://127.0.0.1:11/v1")
    assert ep.keyless_profile(none) is False                       # auth: none has its own rule and reason
    assert ep.credential_origin(none.target.location, "openai", KEY, profile=none)["reason"] == ep.NO_AUTH_REASON
    assert ep.keyless_profile(None) is False
    assert ep.KEYLESS_PROFILE_REASON == REASON


@pytest.mark.parametrize("style,auth", [("openai", None), ("anthropic", None), ("anthropic", "bearer"),
                                        ("responses", None), ("ollama", None)])
def test_at1_effective_header_and_origin_checked_first(env, style, auth):
    _, lens = env
    p = save(lens, e7d8_evidence(), style=style)
    assert ep.effective_auth_header(style, auth, p) == ep.NO_AUTH
    assert ep.credential_origin(URL, style, KEY, auth_header=auth, profile=p) == {"sent": False, "reason": REASON}
    assert ep.credential_origin(URL, style, None, profile=p) == {"sent": False, "reason": REASON}
    c = ep.client_for(URL, MODEL, style, KEY, lambda *a, **k: None, profile=p)
    assert c.api_key is None
    plan = hooks.make_plan("chat", URL, style, MODEL, KEY, [hooks.stage("chat", 1, 1)], profile=p)
    assert plan is None or plan.key_alias == "no-key"
    # --no-key keeps its own reason
    assert ep.credential_origin(URL, style, KEY, profile=p, no_key=True)["reason"] == "--no-key"


def test_at1_keyed_profile_unchanged(env):
    _, lens = env
    p = save(lens, keyed_evidence())
    assert ep.effective_auth_header("openai", None, p) is None
    assert ep.credential_origin(URL, "openai", KEY, profile=p)["sent"] is True
    assert ep.client_for(URL, MODEL, "openai", KEY, lambda *a, **k: None, profile=p).api_key == KEY


# ---------------------------------------------------------------- AT2: chat
def test_at2_chat_sends_no_key_to_a_keyless_profile(env, monkeypatch):
    tmp, lens = env
    pid = save(lens, e7d8_evidence()).id
    stub = Stub()
    r = run(tmp, ["chat", pid, "-m", "hi", "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "echo 1: hi"
    assert len(stub.log) == 1 and stub.keyed() == []


def test_at2_chat_plan_text_and_json(env, monkeypatch):
    tmp, lens = env
    pid = save(lens, e7d8_evidence()).id
    stub = Stub()
    r = run(tmp, ["chat", pid, "--plan-only"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert f"credentials: none ({REASON})" in r.stdout and not stub.log
    r = run(tmp, ["chat", pid, "--plan-only", "--json", "-m", "x"], monkeypatch, stub)
    doc = json.loads(r.stdout)
    assert doc["targets"][0]["credentials"] == {"sent": False, "reason": REASON}
    assert doc["targets"][0]["stages"][0]["credentials"] == "none" and not stub.log


def test_at2_control_keyed_profile_still_sends_the_key(env, monkeypatch):
    tmp, lens = env
    pid = save(lens, keyed_evidence()).id
    stub = Stub()
    from modellens import keys
    keys.bind(URL)                # v0.60.0 (owner item 1): a loopback host gets the key once bound
    r = run(tmp, ["chat", pid, "-m", "hi", "--no-log"], monkeypatch, stub)
    assert r.exit_code == 1
    assert len(stub.keyed()) == 1 and stub.keyed()[0]["authorization"] == f"Bearer {KEY}"
    assert "127.0.0.1 refused the key (HTTP 403)" in r.stderr
    assert "token=stub0" not in r.output and "keys.example/…" in r.stderr


def test_at2_responses_style_keyless_chat_plan(env, monkeypatch):
    tmp, lens = env
    pid = save(lens, e7d8_evidence(), style="responses").id
    r = run(tmp, ["chat", pid, "--plan-only"], monkeypatch, Stub())
    assert r.exit_code == 0, r.output
    assert f"credentials: none ({REASON})" in r.stdout


# ---------------------------------------------------------------- AT4: the other commands on a stored profile
def test_at4_evaluate_sends_no_key(env):
    _, lens = env
    p = save(lens, e7d8_evidence())
    api = Rec(FakeAPI(served=MODEL))
    lens.evaluate(p.id, "arith-smoke", max_tokens=16, limit=2, transport=api)
    assert api.log and api.keyed() == []
    assert lens.evaluator_for(p).client.api_key is None           # mll-modify compare's evaluators too
    keyed = save(lens, keyed_evidence(), location="http://127.0.0.1:10/v1")
    assert lens.evaluator_for(keyed).client.api_key is None       # core 0.68.0: a loopback host needs a binding
    from modellens import keys
    keys.bind("http://127.0.0.1:10")
    assert lens.evaluator_for(keyed).client.api_key == KEY        # control
    assert lens.evaluator_for(p).client.api_key is None           # first probed without a key: never, bound or not


def test_at4_evaluate_plan_says_none(env, monkeypatch):
    tmp, lens = env
    pid = save(lens, e7d8_evidence()).id
    api = Rec(FakeAPI(served=MODEL))
    r = run(tmp, ["evaluate", pid, "--suite", "arith-smoke", "--plan-only"], monkeypatch, api)
    assert r.exit_code == 0, r.output
    assert f"credentials: none ({REASON})" in r.stdout and not api.log


def test_at4_route_suggest_refresh_sends_no_key(env):
    _, lens = env
    p = save(lens, e7d8_evidence("acme/model-x") + [
        E(field="deployment.listing_shape", value="openrouter", confidence=0.9, source="keyless:GET /models")],
        model="acme/model-x")
    api = Rec(lambda m, u, h, b: (404, {}, {"error": {"message": "nope"}}))
    lens.route_suggest(p.id, refresh=True, transport=api)
    assert api.log and api.keyed() == []


def test_at4_drift_of_a_keyless_profile_runs_without_the_key(env, monkeypatch):
    """v0.60.0 (check ladder, owner item 6: drift history for every profile): the 0.52.1 refusal became an unkeyed drift;
    the key never goes there (`keys.pick_stored`), `--auth key` refuses before any plan."""
    tmp, lens = env
    pid = save(lens, e7d8_evidence()).id
    api = Rec(FakeAPI(served=MODEL))
    for extra in (["--plan-only", "--json"], ["--auth-header", "bearer", "--plan-only", "--json"]):
        r = run(tmp, ["drift", pid, *extra], monkeypatch, api)
        assert r.exit_code == 0, (extra, r.output)
        assert json.loads(r.stdout)["targets"][0]["credentials"]["sent"] is False
    r = run(tmp, ["drift", pid, "--auth", "key"], monkeypatch, api)
    assert r.exit_code == 2 and "plan:" not in r.output
    assert api.log == []
    r = run(tmp, ["drift", pid], monkeypatch, api)
    assert r.exit_code in (0, 3), r.output
    assert api.log and api.keyed() == [] and KEY not in r.output
    assert run(tmp, ["drift", pid, "--history"], monkeypatch, api).exit_code == 0


def test_at4_sweep_takes_the_keyless_profile_without_the_key(env, monkeypatch):
    tmp, lens = env
    save(lens, e7d8_evidence())
    r = run(tmp, ["drift", "--all", "--plan-only", "--json"], monkeypatch, Rec(FakeAPI(served=MODEL)))
    assert r.exit_code == 0, r.output
    assert [t["credentials"]["sent"] for t in json.loads(r.stdout)["targets"]] == [False]


def test_at4_control_probe_of_the_same_url_sends_the_key(env, monkeypatch):
    tmp, lens = env
    save(lens, e7d8_evidence())
    stub = Stub(mode="chat-echo")
    r = run(tmp, ["probe", URL, "--model", MODEL, "--no-guardrails"], monkeypatch, stub)
    assert stub.keyed(), r.output
    assert all(h.get("authorization") == f"Bearer {KEY}" for h in stub.keyed())


# ----------------------------------------------------------------: the drift-store path (recorded, unfixed)
def test_m2_drift_store_keeps_keyless_recon(env):
    """A keyed stage stored by drift (`drift.store` → `replace_stages`) never runs `_recon_scoped`, so keyless:recon
    survives next to endpoint:* items: how e7d8 got its shape. Unfixed on purpose: the profile stays keyless
    for K1, and since 0.52.1 that drift sent no key."""
    _, lens = env
    k = [e for e in e7d8_evidence() if e.source.startswith(("keyless:", "user"))]
    p = save(lens, k)
    api = Rec(FakeAPI(served=MODEL))
    lens.drift(p.id, transport=api)
    after = lens.get(p.id)
    assert any(e.source == "keyless:recon" for e in after.evidence)
    assert any(e.source.startswith("endpoint:") for e in after.evidence)
    assert ep.keyless_profile(after) and api.log and api.keyed() == []
