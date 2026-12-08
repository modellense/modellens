# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0: the anonymous check, the gateway shape signature and the
reported cost. Loopback stubs in process only; no network."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import chatcheck, cli, hooks, verdict
from modellens.detectors import endpoint as ep
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parent.parent
KEY = "sk-v0540-0123456789abcdefghij"
BASE = "http://127.0.0.1:9"
URL = BASE + "/v1"
MODEL = "qwen2.5-0.5b-instruct"
CRED = {"authorization", "x-api-key", "x-goog-api-key"}


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    """A test_server stub in process; every request's headers recorded."""

    def __init__(self, mode="gateway-cost", base=BASE):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode, max_requests=1000))
        self.log: list[tuple] = []
        self.base = base

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {}), body))
        assert url.startswith(self.base), url
        r = self.c.request(method, url[len(self.base):], json=body, headers=dict(headers or {}))
        try:
            data = r.json()
        except ValueError:
            data = r.text
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, data

    def chat_posts(self):
        return [(u, h, b) for m, u, h, b in self.log if m == "POST" and u.endswith(("/chat/completions", "/messages"))]

    def keyed(self):
        return [h for _, _, h, _ in self.log if {k.lower() for k in h} & CRED]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield tmp_path, lens
    lens.close()


def run(tmp, args, monkeypatch, transport=None):
    if transport is not None:
        monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], catch_exceptions=False)


def only_profile(lens):
    rows = lens.store.list()
    assert len(rows) == 1
    return lens.store.get(rows[0]["id"])


# ---------------------------------------------------------------- AT1: probe --no-key --chat-check
def test_at1_probe_chat_check_sends_no_credential(env, monkeypatch):
    tmp, lens = env
    stub = Stub("gateway-cost")
    r = run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert stub.keyed() == []                                     # never a credential header
    posts = stub.chat_posts()
    assert len(posts) == 1
    url, headers, body = posts[0]
    assert url == URL + "/chat/completions"
    from modellens import free as fr
    assert body == fr.check_body(MODEL)                           # the pinned free-check body
    assert "  anonymous check: answered (HTTP 200)" in r.output
    p = only_profile(lens)
    v = p.get(chatcheck.FIELD)
    assert v["outcome"] == "answered" and v["status"] == 200 and v["cost_zero"] is True
    srcs = {e.source for e in p.evidence}
    assert chatcheck.SOURCE in srcs and "keyless:sig:gw-usage-cost-byok" in srcs
    assert p.get("deployment.gateway") == "openrouter-style usage accounting"
    assert KEY not in json.dumps(p.model_dump(mode="json"))
    # no timing, no reply models, no keyed evidence from the check
    assert p.get("deployment.reply_models") is None and p.get("deployment.timing") is None
    shown = run(tmp, ["show", p.id], monkeypatch)
    assert "  anonymous: yes (answered an anonymous check on " in shown.output and "reported cost 0" in shown.output
    assert "chat open without a key (measured" in shown.output


def test_at1_plan_only_counts_the_check(env, monkeypatch):
    tmp, _ = env
    stub = Stub("gateway-cost")
    r = run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check", "--plan-only", "--json"], monkeypatch,
            stub)
    assert r.exit_code == 0, r.output
    doc = json.loads(r.output)
    st = {s["name"]: s for t in doc["targets"] for s in t["stages"]}
    assert st["anonymous check"]["requests_min"] == st["anonymous check"]["requests_max"] == 1
    assert st["anonymous check"]["credentials"] == "none" and doc["targets"][0]["credentials"]["sent"] is False
    assert stub.log == []


@pytest.mark.parametrize("args,needle", [
    (["--model", MODEL, "--chat-check"], "--chat-check goes with --no-key"),
    (["--no-key", "--chat-check"], "--chat-check needs --model"),
    (["--model", MODEL, "--no-key", "--chat-check", "--style", "gemini"], "OpenAI or Anthropic style only"),
])
def test_at2_refusals_before_any_request(env, monkeypatch, args, needle):
    tmp, lens = env
    stub = Stub("gateway-cost")
    r = run(tmp, ["probe", URL, *args], monkeypatch, stub)
    assert r.exit_code == 2, r.output
    assert needle in r.output
    assert stub.log == [] and lens.store.list() == []


# ---------------------------------------------------------------- outcome classes (m2) and the keep rule
@pytest.mark.parametrize("status,data,want", [
    (200, {"choices": [{"message": {"content": "MLL"}}], "model": MODEL}, "answered"),
    (401, {"error": {"message": "x"}}, "refused"),
    (402, {"error": {"message": "x"}}, "refused"),
    (403, {"error": {"message": "x"}}, "refused"),
    (400, {"error": {"message": "missing api key"}}, "refused"),
    (400, {"error": {"message": "bad request"}}, "error"),
    (429, {"error": {"message": "slow down"}}, "limited"),
    (404, {"error": {"code": "model_not_found", "message": "The model `x` does not exist"}}, "not served"),
    (500, {"error": {"message": "boom"}}, "error"),
    (307, None, "error"),
    (None, None, "error"),
    (200, "not json", "error"),
    # a token-count or quota 4xx is not a key refusal
    (400, {"error": {"message": "Unsupported parameter: 'max_tokens' is not supported with this model. "
                                "Use 'max_completion_tokens' instead."}}, "error"),
    (400, {"error": {"message": "max_tokens unsupported, use max_completion_tokens"}}, "error"),
    (400, {"error": {"message": "max_tokens must be at least 16"}}, "error"),
    (400, {"error": {"message": "too many tokens in the request"}}, "error"),
    (400, {"error": {"type": "insufficient_quota", "message": "You exceeded your current quota"}}, "limited"),
    (400, {"error": {"message": "invalid token"}}, "refused"),
    (400, {"error": {"message": "Bearer token missing"}}, "refused"),
    (400, {"error": {"message": "access token is expired"}}, "refused"),
    (400, {"error": {"message": "Unauthorized"}}, "refused"),
    (400, {"error": {"message": "authentication required"}}, "refused"),
    (400, {"error": {"message": "missing Authorization header"}}, "refused"),
    (400, {"error": {"message": "insufficient credit balance"}}, "refused"),
])
def test_m2_outcome_classes(status, data, want):
    assert ep.keyless_chat_outcome("openai", status, data, MODEL) == want


def _ev(v):
    return Evidence(field=chatcheck.FIELD, value=v, confidence=0.9, source=chatcheck.SOURCE)


def test_keep_rule_error_never_replaces_answered():
    old = [_ev({"outcome": "answered", "status": 200, "at": "2026-12-01T00:00:00Z"})]
    out = chatcheck.merge(old, [_ev({"outcome": "limited", "status": 429, "at": "2026-12-02T00:00:00Z"})])
    assert len(out) == 1 and out[0].value["outcome"] == "answered"
    assert out[0].value["last_try"] == {"outcome": "limited", "status": 429, "at": "2026-12-02T00:00:00Z"}
    out2 = chatcheck.merge(old, [_ev({"outcome": "refused", "status": 401, "at": "2026-12-03T00:00:00Z"})])
    assert [e.value["outcome"] for e in out2] == ["refused"]
    assert chatcheck.merge(old, []) == old


@pytest.mark.parametrize("mode,want", [("keyless-401", "refused"), ("keyless-429", "limited")])
def test_probe_refused_and_limited(env, monkeypatch, mode, want):
    tmp, lens = env
    stub = Stub(mode)
    r = run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert stub.keyed() == []
    assert only_profile(lens).get(chatcheck.FIELD)["outcome"] == want


def test_limited_rerun_keeps_answered(env, monkeypatch):
    tmp, lens = env
    run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check"], monkeypatch, Stub("gateway-cost"))
    run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check"], monkeypatch, Stub("keyless-429"))
    v = only_profile(lens).get(chatcheck.FIELD)
    assert v["outcome"] == "answered" and v["last_try"]["outcome"] == "limited"


def test_keyless_probe_without_check_keeps_the_check(env, monkeypatch):
    tmp, lens = env
    run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check"], monkeypatch, Stub("gateway-cost"))
    run(tmp, ["probe", URL, "--model", MODEL, "--no-key"], monkeypatch, Stub("gateway-cost"))
    assert only_profile(lens).get(chatcheck.FIELD)["outcome"] == "answered"


# ---------------------------------------------------------------- S3: reported cost (AT3)
@pytest.mark.parametrize("mode,zero,byok", [("gateway-cost", True, False), ("gateway-byok", True, True),
                                            ("gateway-cost-paid", False, False)])
def test_at3_reported_cost_on_a_keyed_probe(env, monkeypatch, mode, zero, byok):
    tmp, lens = env
    r = run(tmp, ["probe", URL, "--model", MODEL, "--no-guardrails"], monkeypatch, Stub(mode))
    assert r.exit_code == 0, r.output
    p = only_profile(lens)
    rc = p.get("deployment.reported_cost")
    assert rc["zero"] is zero and rc["byok"] is byok and rc["replies"] >= 1
    from modellens import special
    free = [c for c in special.categories(p, {"nokey": set(), "offers": {}}) if c["id"] == "free"]
    assert bool(free) is (zero and not byok)
    shown = run(tmp, ["show", p.id], monkeypatch).output
    assert "  reported cost: " in shown and "(gateway usage field, evidence only)" in shown
    assert ("(BYOK)" in shown) is byok


def test_reported_cost_parser():
    assert ep.reported_cost({"usage": {"cost": 0, "is_byok": False}}) == {"cost": 0.0, "byok": False}
    assert ep.reported_cost({"usage": {"cost": "0"}}) is None
    assert ep.reported_cost({"usage": {"cost": float("nan")}}) is None
    assert ep.reported_cost({"usage": {"cost": -1}}) is None
    assert ep.reported_cost({"usage": {"prompt_tokens": 3}}) is None
    assert ep.reported_cost("x") is None


def test_record_usage_unchanged():
    """m7: the passive record's usage fields are not widened by the cost parser."""
    import inspect
    from modellens import plugin_api
    assert "cost" not in inspect.getsource(ep.record_usage)
    assert plugin_api.usage_fields is ep.record_usage or callable(plugin_api.usage_fields)


# ---------------------------------------------------------------- S2: the signature (AT6)
def test_at6_signature_rule_and_regex_timing():
    import time
    from modellens import service_probes as sp
    spec = sp.load()
    rule = next(m for m in spec.matches if m.id == "gw-usage-cost-byok")
    assert rule.kind == "softmatch" and rule.confidence == 0.3 and rule.unverified
    assert rule.fields == {"gateway": "openrouter-style usage accounting"}
    big = '"cost"' + " " * (8 * 1024 * 1024) + "x"
    for rx in rule.body_all:
        t0 = time.perf_counter()
        rx.search(big)
        assert time.perf_counter() - t0 < 2.0


def test_at6_signature_on_a_keyed_first_chat(env, monkeypatch):
    tmp, lens = env
    run(tmp, ["probe", URL, "--model", MODEL, "--no-guardrails"], monkeypatch, Stub("gateway-cost"))
    p = only_profile(lens)
    assert p.get("deployment.gateway") == "openrouter-style usage accounting"
    assert p.get("deployment.service") != "openrouter-style usage accounting"


# ---------------------------------------------------------------- exposure line (S1)
def test_exposure_line_from_the_check():
    def prof(v):
        return build_profile(Target(kind="endpoint", location=URL, model_hint=MODEL, api_style="openai"), [_ev(v)])
    e = verdict.exposure(prof({"outcome": "answered", "status": 200, "at": "2026-12-08T10:00:00Z"}))
    assert e["chat"] == "open without a key (measured 2026-12-08)" and e["state"] == "open"
    e = verdict.exposure(prof({"outcome": "refused", "status": 401, "at": "2026-12-08T10:00:00Z"}))
    assert e["chat"] == "needs a key (measured 2026-12-08)" and e["state"] == "closed"
    # a tried check that did not decide still says it was tried (state unchanged)
    for outcome, words in (("limited", "rate limited"), ("error", "no answer"), ("not served", "model not served")):
        e = verdict.exposure(prof({"outcome": outcome, "status": None, "at": "2026-12-08T10:00:00Z"}))
        assert e["chat"] == f"tried without a key: {words} (2026-12-08)", e
        assert e["state"] == "unknown"
        assert any(w["field"] == "deployment.keyless_chat" for w in e["why"]), e["why"]


# ---------------------------------------------------------------- AT11: no drift stage of its own (v0.55.0: the exposure
# signal reads it through verdict.exposure); refine refuses it
def test_at11_measured_only_and_not_a_drift_signal(env, monkeypatch):
    tmp, lens = env
    run(tmp, ["probe", URL, "--model", MODEL, "--no-key", "--chat-check"], monkeypatch, Stub("gateway-cost"))
    p = only_profile(lens)
    r = run(tmp, ["refine", p.id, "--set", "deployment.keyless_chat=x"], monkeypatch)
    assert r.exit_code == 2
    r = run(tmp, ["refine", p.id, "--set", "deployment.reported_cost=x"], monkeypatch)
    assert r.exit_code == 2
    from modellens import drift
    assert not any("keyless_chat" in str(v) or "reported_cost" in str(v) for v in drift.STAGES.values())
    assert chatcheck.STAGE in hooks.KEYLESS_STAGES and chatcheck.FREE_STAGE in hooks.KEYLESS_STAGES


# ----------------------------------------------------------------: one profile key
def test_m2_profile_key_resolves_the_style_once():
    from modellens import drift
    loc = "https://api.anthropic.com"
    p = build_profile(Target(kind="endpoint", location=loc, model_hint="claude-x", api_style=None),
                      [_ev({"outcome": "answered", "status": 200, "at": "2026-12-08T10:00:00Z"})])
    want = chatcheck.base_key(loc, "anthropic")
    assert want != chatcheck.base_key(loc, "openai")
    assert chatcheck.profile_key(p) == want
    assert drift.chat_candidate(p) == (want, "claude-x")

    class Store:
        saved: list = []

        def list(self):
            return [{"id": p.id, "kind": "endpoint"}]

        def get(self, pid):
            return p if pid == p.id else None

        def save(self, q):
            self.saved.append(q.id)

    class Lens:
        store = Store()

    idx = chatcheck.Index(Lens(), offers=[])
    assert idx.get(want, "claude-x") is not None
    n = chatcheck.apply_profiles(Lens(), want, "claude-x", {"outcome": "refused", "status": 401,
                                                            "at": "2026-12-09T10:00:00Z"})
    assert n == 1 and Lens.store.saved == [p.id]
