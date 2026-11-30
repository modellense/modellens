# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.13.1: endpoints that reject `temperature` (Claude 4.7+, OpenAI reasoning models)."""
from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path

import pytest


from modellens.detectors import endpoint as ep
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
ANTHROPIC_MSG = {"type": "error", "error": {"type": "invalid_request_error",
                                            "message": "`temperature` is deprecated for this model."}}
OPENAI_MSG = {"error": {"message": "Unsupported value: 'temperature' does not support 0.0 with this model. Only the "
                                   "default (1) value is supported.", "type": "invalid_request_error",
                        "param": "temperature", "code": "unsupported_value"}}


class TempAPI:
    """Wraps an OpenAI-style fake. `reject`: 'any' rejects every temperature, 'non-default' everything but 1.0,
    None accepts everything. Anthropic style answers in the Messages API shape."""

    def __init__(self, style="openai", reject="any", served="claude-haiku-5-5", error=None, status=400):
        self.style, self.reject, self.error, self.status = style, reject, error, status
        self.inner = FakeAPI(served=served, persona="I am Claude, made by Anthropic.")
        self.bodies: list[dict] = []

    def rejects(self, body):
        if "temperature" not in body or self.reject is None:
            return False
        return self.reject == "any" or body["temperature"] != 1.0

    def __call__(self, method, url, headers, body):
        if body is not None:
            self.bodies.append(copy.deepcopy(body))
        if body is not None and self.rejects(body):
            err = self.error if self.error is not None else (ANTHROPIC_MSG if self.style == "anthropic"
                                                             else OPENAI_MSG)
            return self.status, {}, err
        if method == "GET":
            return self.inner(method, url.split("?", 1)[0], headers, body)
        if self.style == "anthropic":
            ob = dict(body)
            ob["messages"] = ([{"role": "system", "content": body["system"]}] if body.get("system") else []) + \
                body["messages"]
            st, h, d = self.inner(method, url, headers, ob)
            ch = d["choices"][0]
            return st, {}, {"model": d["model"], "content": [{"type": "text", "text": ch["message"]["content"]}],
                            "stop_reason": "end_turn", "usage": {"input_tokens": d["usage"]["prompt_tokens"],
                                                                 "output_tokens": 5}}
        return self.inner(method, url, headers, body)

    def chats(self):
        return [b for b in self.bodies if "messages" in b]


def _detect(api, style, guardrails=False):
    base = "http://127.0.0.1:1" + ("/v1" if style == "openai" else "")
    return ep.detect_endpoint(base, "claude-haiku-5-5", style, None, guardrails, api)


def _val(evs, field):
    x = [e for e in evs if e.field == field]
    return x[-1] if x else None


# ---------------------------------------------------------------- 1, 2: rejected temperature is retried and remembered

@pytest.mark.parametrize("style", ["anthropic", "openai"])
def test_0131_1_rejected_temperature_retried_once_then_never_sent(style):
    api = TempAPI(style=style)
    ev, details = _detect(api, style)
    chats = api.chats()
    assert "temperature" in chats[0] and "temperature" not in chats[1]      # the check, then its retry
    assert chats[0]["messages"] == chats[1]["messages"]
    assert all("temperature" not in b for b in chats[1:])
    sc = _val(ev, "deployment.sampling_control")
    assert sc.value == "temperature not accepted; provider default used" and sc.confidence == 0.9
    assert ("deprecated" if style == "anthropic" else "Only the default") in sc.note
    assert details["temperature_ok"] is False
    assert details["calls"] == len(chats) + 1           # v0.43.2 (A6): the keyed GET /models counts too


def test_0131_2_non_default_only_endpoint_is_retried():
    api = TempAPI(style="openai", reject="non-default")
    ev, details = _detect(api, "openai")
    assert details["temperature_ok"] is False
    assert all("temperature" not in b for b in api.chats()[1:])


# ---------------------------------------------------------------- 3: endpoints that accept temperature

def test_0131_3_openai_accepting_endpoint_sends_the_0130_bodies():
    """Every chat request still carries temperature 0.0, exactly as in 0.13.0."""
    api = TempAPI(style="openai", reject=None, served="gpt-4o-2024-08-06")
    ev, details = _detect(api, "openai", guardrails=True)
    assert all(b["temperature"] == 0.0 for b in api.chats())
    assert _val(ev, "deployment.sampling_control").value == "temperature accepted"
    assert details["temperature_ok"] is True


def test_0131_3_anthropic_accepting_endpoint_sends_zero_after_the_check():
    api = TempAPI(style="anthropic", reject=None, served="claude-haiku-4-5-20251001")
    ev, details = _detect(api, "anthropic")
    assert all(b.get("temperature") == 0.0 for b in api.chats())
    assert _val(ev, "deployment.sampling_control").value == "temperature accepted"


def test_0131_3_anthropic_without_the_check_omits_temperature():
    api = TempAPI(style="anthropic", reject=None)
    c = ep.ChatClient("http://127.0.0.1:1", "m", "anthropic", None, api)
    c.chat("hi")
    assert "temperature" not in api.chats()[0]
    c.chat("hi", temperature=0.3)                       # an explicit value is sent
    assert api.chats()[1]["temperature"] == 0.3


def test_0131_3_openai_without_the_check_sends_zero():
    api = TempAPI(style="openai", reject=None)
    c = ep.ChatClient("http://127.0.0.1:1/v1", "m", "openai", None, api)
    c.chat("hi")
    assert api.chats()[0]["temperature"] == 0.0


# ---------------------------------------------------------------- 4: adversarial errors

@pytest.mark.parametrize("error,status", [
    ({"error": {"message": "temperature must be between 0 and 2"}}, 400),
    ({"error": {"message": "max_tokens is too large"}}, 400),
    ({"error": {"message": "temperature is not supported"}}, 429),
    ({"error": {"message": "temperature is not supported"}}, 500),
    ("temperature", 400),
    (["temperature deprecated"], 400),
    ({"detail": "bad request"}, 400),
    (None, 400),
])
def test_0131_4_other_errors_are_not_retried(error, status):
    api = TempAPI(style="openai", error=error if error is not None else {}, status=status)
    c = ep.ChatClient("http://127.0.0.1:1/v1", "m", "openai", None, api)
    r = c.chat("hi")
    assert r.status == status and len(api.chats()) == 1 and c.temperature_ok is None


@pytest.mark.parametrize("msg", ["Unsupported parameter: 'temperature' is not supported with this model.",
                                 "`temperature` is deprecated for this model.",
                                 "TEMPERATURE NOT ALLOWED for reasoning models",
                                 "temperature: this model does not support it"])
def test_0131_4_known_wordings_are_retried(msg):
    api = TempAPI(style="openai", error={"error": {"message": msg}})
    c = ep.ChatClient("http://127.0.0.1:1/v1", "m", "openai", None, api)
    assert c.chat("hi").status == 200 and c.temperature_ok is False and len(api.chats()) == 2


def test_0131_4_one_retry_only():
    class Always400(TempAPI):
        def __call__(self, method, url, headers, body):
            self.bodies.append(copy.deepcopy(body))
            return 400, {}, OPENAI_MSG
    api = Always400()
    c = ep.ChatClient("http://127.0.0.1:1/v1", "m", "openai", None, api)
    r = c.chat("hi")
    assert r.status == 400 and len(api.chats()) == 2 and len(c.calls) == 2


def test_0131_4_request_without_temperature_is_not_retried():
    api = TempAPI(style="anthropic", error={"error": {"message": "`temperature` is deprecated"}})
    api.reject = None
    c = ep.ChatClient("http://127.0.0.1:1", "m", "anthropic", None, api)
    c.chat("hi")
    assert len(api.chats()) == 1


def test_0131_4_provider_message_is_escaped_and_short():
    api = TempAPI(style="openai", error={"error": {"message": "temperature deprecated \x1b[31m" + "x" * 500}})
    ev, _ = _detect(api, "openai")
    note = _val(ev, "deployment.sampling_control").note
    assert "\x1b" not in note and "\\x1b" in note and len(note) <= 260


def test_0131_4_failed_check_still_raises_for_other_errors():
    api = TempAPI(style="openai", error={"error": {"message": "invalid api key"}}, status=401)
    with pytest.raises(RuntimeError, match="HTTP 401"):
        _detect(api, "openai")


# ---------------------------------------------------------------- 5: refine, fingerprint, evaluate

def test_0131_5_evaluate_with_explicit_temperature_retries():
    from modellens.evals.evaluators import EndpointEvaluator
    api = TempAPI(style="openai")
    ev = EndpointEvaluator("http://127.0.0.1:1/v1", "m", "openai", transport=api)
    out = ev.generate(["a", "b"], 20, 0.0, None)
    assert len(out) == 2 and len(api.chats()) == 3


# ---------------------------------------------------------------- 6: the test server's modes

def _load_server():
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


def _server_transport(app):
    from starlette.testclient import TestClient
    c = TestClient(app)

    def transport(method, url, headers, body):
        r = c.request(method, url.split("http://testserver", 1)[-1], json=body)
        return r.status_code, dict(r.headers), r.json()
    return transport


@pytest.mark.parametrize("style", ["openai", "anthropic"])
@pytest.mark.parametrize("mode", ["no-temperature", "temperature-default-only"])
def test_0131_6_test_server_modes(style, mode):
    ts = _load_server()
    t = _server_transport(ts.make_stub_app(mode=mode, max_requests=100))
    base = "http://testserver" + ("/v1" if style == "openai" else "")
    ev, details = ep.detect_endpoint(base, "qwen2.5-0.5b-instruct", style, None, True, t)
    assert _val(ev, "deployment.sampling_control").value.startswith("temperature not accepted")


@pytest.mark.parametrize("style", ["openai", "anthropic"])
def test_0131_6_test_server_message_shapes(style):
    from starlette.testclient import TestClient
    ts = _load_server()
    c = TestClient(ts.make_stub_app(mode="no-temperature", max_requests=100))
    body = {"model": "m", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1, "temperature": 1.0}
    r = c.post("/v1/messages" if style == "anthropic" else "/v1/chat/completions", json=body)
    assert r.status_code == 400
    msg = r.json()["error"]["message"]
    assert ("deprecated" in msg) if style == "anthropic" else ("not supported" in msg)
    body.pop("temperature")
    assert c.post("/v1/messages" if style == "anthropic" else "/v1/chat/completions", json=body).status_code == 200
    c2 = TestClient(ts.make_stub_app(mode="temperature-default-only", max_requests=100))
    assert c2.post("/v1/chat/completions", json={**body, "temperature": 1.0}).status_code == 200
    assert c2.post("/v1/chat/completions", json={**body, "temperature": 0.0}).status_code == 400


def test_0131_6_default_mode_accepts_temperature_as_before():
    ts = _load_server()
    t = _server_transport(ts.make_stub_app(mode=None, max_requests=100))
    ev, details = ep.detect_endpoint("http://testserver/v1", "qwen2.5-0.5b-instruct", "openai", None, True, t)
    assert _val(ev, "deployment.sampling_control").value == "temperature accepted"


# ---------------------------------------------------------------- fixes (F1, F2, m1, m2, m4, m6, N2, N3)

def test_0131_F2_evaluate_records_that_temperature_was_not_sent(tmp_path):
    from modellens.evals.evaluators import EndpointEvaluator
    api = TempAPI(style="openai")
    ev = EndpointEvaluator("http://127.0.0.1:1/v1", "m", "openai", transport=api)
    ev.generate(["a"], 20, 0.0, None)
    assert ev.describe["temperature"] == "not accepted; provider default used"
    ok = EndpointEvaluator("http://127.0.0.1:1/v1", "m", "openai", transport=TempAPI(style="openai", reject=None))
    ok.generate(["a"], 20, 0.0, None)
    assert "temperature" not in ok.describe


def test_0131_F2_evaluator_starts_from_the_profile(tmp_path):
    from modellens.service import ModelLens
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    api = TempAPI(style="openai")
    p, _ = lens.probe("http://127.0.0.1:1/v1", "claude-haiku-5-5", "openai", transport=api, guardrails=False)
    ev = lens.evaluator_for(p, transport=api)
    assert ev.client.temperature_ok is False
    lens.close()


def test_0131_m1_after_id_is_url_encoded():
    urls = []

    def api(method, url, headers, body):
        urls.append(url)
        if len(urls) == 1:
            return 200, {}, {"data": [{"id": "a&limit=1#x"}], "has_more": True, "last_id": "a&limit=1#x"}
        return 200, {}, {"data": [{"id": "b"}], "has_more": False, "last_id": "b"}
    c = ep.ChatClient("http://127.0.0.1:1", "m", "anthropic", None, api)
    assert c.list_models() == ["a&limit=1#x", "b"]
    assert "after_id=a%26limit%3D1%23x" in urls[1]


@pytest.mark.parametrize("msg", ["temperature 3.0 is not supported; must be between 0 and 2",
                                 "temperature: value not allowed, expected a number in [0, 2]"])
def test_0131_m2_range_errors_are_not_retried(msg):
    api = TempAPI(style="openai", error={"error": {"message": msg}})
    c = ep.ChatClient("http://127.0.0.1:1/v1", "m", "openai", None, api)
    assert c.chat("hi", temperature=3.0).status == 400 and len(api.chats()) == 1


def test_0131_N2_a_retry_that_raises_is_counted():
    seen = []

    def api(method, url, headers, body):
        seen.append(body)
        if len(seen) == 1:
            return 400, {}, OPENAI_MSG
        raise ConnectionError("reset")
    c = ep.ChatClient("http://127.0.0.1:1/v1", "m", "openai", None, api)
    with pytest.raises(ConnectionError):
        c.chat("hi")
    assert len(c.calls) == 2


def test_0131_N3_format_characters_are_escaped():
    assert ep.escape_control("a‮b​c d") == "a\\u202eb\\u200bc\\u2028d"

