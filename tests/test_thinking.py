# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.15.1: short probes on models that think by default (plan v0.15.1, tests 1-6)."""
from __future__ import annotations

import copy
import importlib.util
import sys
from pathlib import Path

import pytest

from modellens import progress as pg
from modellens.detectors import endpoint as ep
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:1"
REFUSE_DISABLE = {"type": "error", "error": {"type": "invalid_request_error",
                                             "message": "thinking.type: 'disabled' is not supported for this model."}}


class ThinkAPI:
    """Anthropic-style model that thinks by default: without `thinking: disabled` (and without a large low-effort
    budget) every request spends its whole max_tokens on thinking and returns no text. `can_disable` False: the
    disabled request is a 400 naming thinking."""

    def __init__(self, thinks=True, can_disable=True, disabled_error=None, fallback_fails=False):
        self.thinks, self.can_disable, self.disabled_error = thinks, can_disable, disabled_error
        self.fallback_fails = fallback_fails
        self.fake = FakeAPI(served="claude-haiku-5-5", persona="I am Claude.")
        self.bodies: list[dict] = []

    def __call__(self, method, url, headers, body):
        if method == "GET":
            return 200, {}, {"data": [{"id": "claude-haiku-5-5", "type": "model"}], "has_more": False}
        self.bodies.append(copy.deepcopy(body))
        if "temperature" in body:
            return 400, {}, {"type": "error", "error": {"type": "invalid_request_error",
                                                        "message": "`temperature` is deprecated for this model."}}
        disabled = body.get("thinking") == {"type": "disabled"}
        if disabled and not self.can_disable:
            return 400, {}, self.disabled_error or REFUSE_DISABLE
        big_low = body.get("output_config") == {"effort": "low"} and body["max_tokens"] >= 1024
        if big_low and self.fallback_fails:
            return 400, {}, {"type": "error", "error": {"message": "effort is not supported"}}
        if self.thinks and not disabled and not big_low:
            return 200, {}, {"model": "claude-haiku-5-5", "content": [{"type": "thinking", "thinking": ""}],
                             "stop_reason": "max_tokens",
                             "usage": {"input_tokens": 30, "output_tokens": body["max_tokens"]}}
        text = self.fake.reply(body["messages"][-1]["content"])
        return 200, {}, {"model": "claude-haiku-5-5", "content": [{"type": "text", "text": text}],
                         "stop_reason": "end_turn", "usage": {"input_tokens": 30, "output_tokens": 9}}

    def chats(self):
        return self.bodies


def _detect(api, guardrails=False, progress=None):
    return ep.detect_endpoint(BASE, "claude-haiku-5-5", "anthropic", None, guardrails, api,
                              progress=progress)


def _val(evs, f):
    x = [e for e in evs if e.field == f]
    return x[-1] if x else None


def _want_text(body):
    return body["max_tokens"] > 1


# ---------------------------------------------------------------- 1: disabling allowed

def test_0151_1_thinking_disabled_after_one_retry():
    api = ThinkAPI()
    ev, details = _detect(api)
    assert _val(ev, "training.knowledge_cutoff").value == "October 2023"
    assert _val(ev, "guardrails.system_prompt").value == "none reported"
    want = [b for b in api.chats() if _want_text(b)]
    assert "thinking" not in want[0] and want[1]["thinking"] == {"type": "disabled"}
    assert want[0]["messages"] == want[1]["messages"]
    assert all(b["thinking"] == {"type": "disabled"} for b in want[1:])        # learned: no more wasted requests
    assert len(want) == 3 + 1                                                   # identity, cutoff, system + 1 retry
    assert all("thinking" not in b for b in api.chats() if not _want_text(b))  # check and tokenizer untouched
    t = _val(ev, "deployment.thinking_default")
    assert t.value == "thinks by default; disabled for probes" and t.confidence == 0.9
    assert details["thinking_mode"] == "disabled"


def test_0151_1_guardrails_use_the_learned_mode():
    api = ThinkAPI()
    ev, details = _detect(api, guardrails=True)
    assert not any(r["outcome"] == "error" for r in details["guardrail_results"])
    g = [b for b in api.chats() if b["max_tokens"] == 250]
    assert len(g) == 9 and all(b["thinking"] == {"type": "disabled"} for b in g)


# ---------------------------------------------------------------- 2: disabling refused

def test_0151_2_budget_fallback_when_disabling_is_refused():
    api = ThinkAPI(can_disable=False)
    ev, details = _detect(api)
    assert _val(ev, "training.knowledge_cutoff").value == "October 2023"
    want = [b for b in api.chats() if _want_text(b)]
    assert "thinking" not in want[0] and want[1]["thinking"] == {"type": "disabled"}
    assert want[2]["max_tokens"] == want[0]["max_tokens"] + ep.THINKING_HEADROOM
    assert want[2]["output_config"] == {"effort": "low"} and "thinking" not in want[2]
    for b in want[3:]:
        assert b["output_config"] == {"effort": "low"} and "thinking" not in b and b["max_tokens"] >= 1024
    assert len(want) == 3 + 2
    assert _val(ev, "deployment.thinking_default").value == \
        "thinks by default; cannot be disabled, larger budget used"
    assert details["thinking_mode"] == "budget"


# ---------------------------------------------------------------- 3: models that answer

def test_0151_3_models_that_answer_are_unchanged():
    api = ThinkAPI(thinks=False)
    ev, details = _detect(api)
    assert all("thinking" not in b and "output_config" not in b for b in api.chats())
    assert _val(ev, "deployment.thinking_default") is None and details["thinking_mode"] is None


def _load(name):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "tests" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 4: adversarial

def test_0151_4_empty_text_with_end_turn_is_not_retried():
    seen = []

    def api(method, url, headers, body):
        seen.append(body)
        return 200, {}, {"content": [], "stop_reason": "end_turn"}
    c = ep.ChatClient(BASE, "m", "anthropic", None, api)
    c.chat("hi", max_tokens=20, want_text=True)
    assert len(seen) == 1 and c.thinking_mode is None


def test_0151_4_other_400_on_the_disabled_retry_is_returned():
    api = ThinkAPI(can_disable=False, disabled_error={"error": {"message": "overloaded"}})
    c = ep.ChatClient(BASE, "m", "anthropic", None, api)
    r = c.chat("Month YYYY?", max_tokens=20, want_text=True)
    assert r.status == 400 and c.thinking_mode is None and len(api.bodies) == 2


def test_0151_4_fallback_failing_is_returned():
    api = ThinkAPI(can_disable=False, fallback_fails=True)
    c = ep.ChatClient(BASE, "m", "anthropic", None, api)
    r = c.chat("Month YYYY?", max_tokens=20, want_text=True)
    assert r.status == 400 and len(api.bodies) == 3 and c.thinking_mode == "unavailable"   # review F2


def test_0151_4_openai_style_and_want_text_false_never_retry():
    seen = []

    def api(method, url, headers, body):
        seen.append(body)
        return 200, {}, {"choices": [{"message": {"content": ""}, "finish_reason": "length"}]}
    ep.ChatClient(BASE + "/v1", "m", "openai", None, api).chat("hi", max_tokens=20, want_text=True)
    assert len(seen) == 1
    api2 = ThinkAPI()
    c = ep.ChatClient(BASE, "m", "anthropic", None, api2)
    c.chat("hi", max_tokens=20)
    assert len(api2.bodies) == 1


def test_0151_4_transport_error_in_the_retry_propagates():
    n = {"i": 0}

    def api(method, url, headers, body):
        n["i"] += 1
        if n["i"] == 2:
            raise ConnectionError("reset")
        return 200, {}, {"content": [{"type": "thinking", "thinking": ""}], "stop_reason": "max_tokens"}
    c = ep.ChatClient(BASE, "m", "anthropic", None, api)
    with pytest.raises(ConnectionError):
        c.chat("hi", max_tokens=20, want_text=True)
    assert len(c.calls) == 2


# ---------------------------------------------------------------- 5: refine and -v

def test_0151_5_verbose_marks_the_retries(capsys):
    _detect(ThinkAPI(can_disable=False), progress=pg.Progress(level="verbose"))
    err = capsys.readouterr().err
    assert "(retry with thinking disabled)" in err and "(retry with a larger budget)" in err
    assert "+1 or +2 once if the model thinks by default" in ep.plan_line("probe", ep.expected_requests(False))


# ---------------------------------------------------------------- 6: the test server

def _server(mode):
    from starlette.testclient import TestClient
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    ts = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = ts
    spec.loader.exec_module(ts)
    c = TestClient(ts.make_stub_app(mode=mode, max_requests=200))

    def transport(method, url, headers, body):
        r = c.request(method, url.split("http://testserver", 1)[-1], json=body)
        return r.status_code, dict(r.headers), r.json()
    return transport


@pytest.mark.parametrize("mode,value", [("thinks-by-default", "thinks by default; disabled for probes"),
                                        ("thinks-always", "thinks by default; cannot be disabled, larger budget used")])
def test_0151_6_test_server_modes(mode, value):
    ev, details = ep.detect_endpoint("http://testserver", "qwen2.5-0.5b-instruct", "anthropic", None, True,
                                     _server(mode))
    assert _val(ev, "deployment.thinking_default").value == value


# ---------------------------------------------------------------- work review fixes (F1-F3, N2)

class DropsThinkingAPI(ThinkAPI):
    """A gateway that silently drops `thinking` and `output_config`: every want-text answer stays thinking-only."""

    def __call__(self, method, url, headers, body):
        if method == "POST":
            body = {k: v for k, v in body.items() if k not in ("thinking", "output_config")}
            body["max_tokens"] = min(body["max_tokens"], 250)
        return super().__call__(method, url, headers, body)


def test_0151_F1_success_needs_text_not_just_status():
    api = DropsThinkingAPI()
    ev, details = _detect(api)
    assert details["thinking_mode"] == "unavailable"
    assert _val(ev, "deployment.thinking_default").value == "thinks by default; short answers stay empty"


def test_0151_F1_budget_retry_still_thinking_is_not_success():
    class BudgetStillThinks(ThinkAPI):
        def __call__(self, method, url, headers, body):
            if method == "POST" and body.get("output_config"):
                body = {k: v for k, v in body.items() if k != "output_config"}
            return super().__call__(method, url, headers, body)
    api = BudgetStillThinks(can_disable=False)
    c = ep.ChatClient(BASE, "m", "anthropic", None, api)
    r = c.chat("Month YYYY?", max_tokens=20, want_text=True)
    assert r.text == "" and c.thinking_mode == "unavailable"


def test_0151_F2_failed_chain_is_remembered():
    api = DropsThinkingAPI()
    _detect(api, guardrails=True)
    want = [b for b in api.chats() if b["max_tokens"] > 1]
    assert len(want) == 3 + 9 + 2                                  # one chain (both retries) once, never per request


def test_0151_F3_plan_note_is_not_on_one_stage():
    line = ep.plan_line("probe", ep.expected_requests(False))
    assert "identity 1, cutoff 1 (+1 if no date is given), system prompt 1" in line
    assert line.endswith("; +1 or +2 once if the model thinks by default)")


def test_0151_R1_user_correction_survives_refine(tmp_path):
    from modellens.service import ModelLens
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    api = ThinkAPI()
    p, _ = lens.probe(BASE, "claude-haiku-5-5", "anthropic", transport=api, guardrails=False)
    p, _ = lens.correct(p.id, {"deployment.thinking_default": "checked by hand"})
    p, _ = lens.probe(BASE, "claude-haiku-5-5", "anthropic", transport=api, guardrails=False)   # 0.40.0: a re-probe
    assert p.get("deployment.thinking_default") == "checked by hand"
    lens.close()


@pytest.mark.parametrize("status", [429, 500, 503])
def test_0151_R2_transient_error_on_the_budget_retry_leaves_the_mode_unset(status):
    class Flaky(ThinkAPI):
        def __call__(self, method, url, headers, body):
            if method == "POST" and body.get("output_config"):
                self.bodies.append(body)
                return status, {}, {"error": {"message": "busy"}}
            return super().__call__(method, url, headers, body)
    c = ep.ChatClient(BASE, "m", "anthropic", None, Flaky(can_disable=False))
    c.chat("Month YYYY?", max_tokens=20, want_text=True)
    assert c.thinking_mode is None
