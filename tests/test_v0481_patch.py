# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.48.1 (patch, backlog 196-200): the 0.48.0 follow-up fixes. Every request goes to the FAMILY_MODES stubs
of scripts/test_server.py in process (no listener, no network)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from modellens import listing_paths as lp
from modellens.detectors import endpoint as ep
from modellens.progress import Progress
from test_v0480_families import (KEY, LOCAL, MODELS, NEW, Refuse, Stub, invoke, lens, probe,  # noqa: F401
                                 url, _env)

OWN = {"ollama": "/api/tags", "tgi": "/info", "llamacpp": "/props"}


class StageLog(Progress):
    """Requests counted under the stage line printed before them (`[i/n] name (…)`)."""

    def __init__(self):
        super().__init__(level="quiet")
        self.sent: dict[str, int] = {}
        self.current: str | None = None

    def stage(self, text):
        super().stage(text)
        m = re.match(r"\[\d+/\d+\] (.+) \(\d+", text)
        self.current = m[1] if m else text
        self.sent.setdefault(self.current, 0)

    def request(self, *a, **kw):
        super().request(*a, **kw)
        self.sent[self.current] = self.sent.get(self.current, 0) + 1


# ---------------------------------------------------------------- 196: --no-key on the families
@pytest.mark.parametrize("style", ("responses", "gemini"))
def test_196_no_key_with_nothing_to_send_is_refused(lens, style, tmp_path, monkeypatch):
    # v0.56.0 (recorded exception): a base with a path now has three keyless root GETs to send under --no-key
    prep = lens.prepare_probe(url(style), MODELS[style], style, no_key=True)
    assert sum(s.requests_max for s in prep.stages) == 3
    from modellens import listing_paths as lp
    monkeypatch.setattr(lp, "ROOT_KEYLESS", {})                        # without them: the 0.48.1 refusal, unchanged
    with pytest.raises(ep.NoKeyError, match="nothing to send without a key"):
        lens.prepare_probe(url(style), MODELS[style], style, no_key=True)
    monkeypatch.setattr(ep, "requests_transport", Refuse())
    for extra in ((), ("--plan-only", "--json")):
        r = invoke(tmp_path, "probe", url(style), "--style", style, "--model", MODELS[style], "--no-key", *extra)
        assert r.exit_code == 2, r.output
        assert "nothing was sent" in r.output and style in r.output
    assert lens.store.list() == []
    # a base without a path still gets the keyless listing paths (nothing refused)
    prep = lens.prepare_probe("http://testserver", MODELS[style], style, no_key=True)
    assert sum(s.requests_max for s in prep.stages) > 0


@pytest.mark.parametrize("style", LOCAL)
def test_196_no_key_on_a_root_family_reads_its_own_listing(lens, style, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    prep = lens.prepare_probe(url(style), MODELS[style], style, no_key=True)
    st = Stub(f"family-{style}")
    p, _ = lens.probe(url(style), MODELS[style], style, transport=st, no_key=True)
    paths = [x[1] for x in st.log]
    assert OWN[style] in paths
    assert len(st.log) == sum(s.requests_max for s in prep.stages)      # the plan counts it
    assert all(not ({"authorization", "x-api-key", "x-goog-api-key"} & set(h)) for _, _, h, _ in st.log)
    rows = p.fields["deployment.listing_paths"].value
    assert any(OWN[style] in json.dumps(r) for r in rows)
    # a keyed probe still sends it once, from its models stage (the listing-path part leaves it out)
    _, _, st = probe(lens, style, intensity=1)
    assert [x[1] for x in st.log].count(OWN[style]) == 1


# ---------------------------------------------------------------- 197: request_base of a bare /v1 or /api
def test_197_request_base_of_a_bare_v1_or_api_path_is_the_root():
    for style in LOCAL:
        assert ep.request_base("/v1", style) == ""
        assert ep.request_base("/api/", style) == ""
        assert ep.request_base("http://h:11434/v1", style) == "http://h:11434"
        assert ep.request_base("http://h:11434/proxy", style) == "http://h:11434/proxy"
    o = ep.credential_origin("http://h:11434/v1", "ollama", KEY, auth_header="bearer")
    assert o["sent"] is True and o["path_prefix"] == ""
    assert ep.request_base("/v1", "openai") == "/v1"
    assert ep.request_base("/v1", "anthropic") == "/v1"


# ---------------------------------------------------------------- 198: the credentials reason of stored family profiles
@pytest.mark.parametrize("style", LOCAL)
def test_198_stored_local_family_profile_names_the_style_reason(lens, style, tmp_path, monkeypatch):
    p, _, _ = probe(lens, style)
    assert p.fields["deployment.auth_header_used"].value == "none"
    reason = ep.NO_KEY_STYLE_REASON.format(style=style)
    assert ep.credential_origin(url(style), style, KEY, profile=p) == {"sent": False, "reason": reason}
    # --auth-header bearer over a stored none: the plan says what the client sends
    o = ep.credential_origin(url(style), style, KEY, auth_header="bearer", profile=p)
    assert o["sent"] is True and o["header"] == "authorization: bearer"
    assert ep.effective_auth_header(style, "bearer", p) == "bearer"
    # a NAME that withholds the key still names the auth: none endpoint
    assert ep.credential_origin(url(style), style, KEY, auth_header=ep.NO_AUTH, profile=p)["reason"] == ep.NO_AUTH_REASON
    monkeypatch.setattr(ep, "requests_transport", Refuse())
    r = invoke(tmp_path, "drift", p.id, "--plan-only", "--json", env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert reason in r.stdout and ep.NO_AUTH_REASON not in r.stdout
    # drift keeps refusing a header on a profile stored `none` (no key starts flowing), naming the style's reason
    r = invoke(tmp_path, "drift", p.id, "--auth-header", "bearer", "--plan-only", "--json",
               env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2, r.output
    assert f"{style} style stores none" in r.output and "NAME probe" not in r.output and KEY not in r.output


def test_198_stored_responses_profile_keeps_its_header(lens):
    p, _, _ = probe(lens, "responses")
    o = ep.credential_origin(url("responses"), "responses", KEY, profile=p)
    assert o["sent"] is True and o["header"] == "authorization: bearer"


def test_198_name_note_for_a_local_family_says_none_is_sent(lens, tmp_path, monkeypatch):
    home = Path(tmp_path / "home")
    home.mkdir(parents=True, exist_ok=True)
    (home / "endpoints.yaml").write_text("version: 1\nendpoints:\n  - name: my-ollama\n"
                                         "    base_url: 'http://127.0.0.1:11434'\n"
                                         "    api_style: ollama\n    auth: none\n    region: 'local'\n    local: true\n")
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    notes: list[str] = []
    prep = lens.prepare_probe("my-ollama", "qwen", None, names=True, note=notes.append)
    assert prep.style == "ollama"
    text = " ".join(notes)
    assert "expects no key" in text and "none is sent" in text
    assert "default header" not in text
    notes.clear()
    lens.prepare_probe("my-ollama", "qwen", None, names=True, note=notes.append, auth_header="bearer")
    assert "none is sent" not in " ".join(notes)


# ---------------------------------------------------------------- 199: gemini without --model
def _listing(names):
    def edit(method, path, status, data):
        if method == "GET" and path.startswith("/v1beta/models?"):
            return 200, {"models": [{"name": n} for n in names]}
        return status, data
    return edit


def test_199_gemini_without_model_takes_the_first_id_it_can_name(lens):
    st = Stub("family-gemini", edit=_listing(["tunedModels/mine", "models/bad id", "models/gemini-2.5-flash"]))
    p, _ = lens.probe(url("gemini"), None, "gemini", transport=st, api_key=KEY, guardrails=False)
    posts = st.posts()
    assert posts and all(x[1].startswith("/v1beta/models/gemini-2.5-flash:") for x in posts), [x[1] for x in posts]
    assert p.target.model_hint in (None, "gemini-2.5-flash")


def test_199_gemini_with_no_usable_listed_id_stops_before_any_chat(lens, tmp_path, monkeypatch):
    st = Stub("family-gemini", edit=_listing(["tunedModels/mine", "models/bad id"]))
    with pytest.raises(RuntimeError, match="--model"):
        lens.probe(url("gemini"), None, "gemini", transport=st, api_key=KEY, guardrails=False)
    assert st.posts() == [] and not any("MODEL" in x[1] for x in st.log)
    st = Stub("family-gemini", edit=_listing(["tunedModels/mine"]))
    monkeypatch.setattr(ep, "requests_transport", st)
    r = invoke(tmp_path, "probe", url("gemini"), "--style", "gemini", env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 1, r.output
    assert "--model" in r.output and st.posts() == []


def test_199_a_gemini_send_without_a_model_never_uses_a_placeholder_path():
    c = ep.client_for("http://testserver/v1beta", None, "gemini", KEY, Refuse())
    with pytest.raises(RuntimeError, match="--model"):
        c.chat("hi", max_tokens=1)


# ---------------------------------------------------------------- 200: the missing tests
@pytest.mark.parametrize("style", NEW)
def test_200_requests_per_stage_stay_within_the_plan(lens, style):
    prep = lens.prepare_probe(url(style), MODELS[style], style, api_key=KEY, guardrails=True, intensity=1)
    plan = {s.name: (s.requests_min, s.requests_max) for s in prep.stages}
    log = StageLog()
    _, _, st = probe(lens, style, guardrails=True, intensity=1, progress=log)
    assert sum(log.sent.values()) == len(st.log)
    assert set(log.sent) <= set(plan), (log.sent, plan)
    for name, n in log.sent.items():
        lo, hi = plan[name]
        assert lo <= n and (hi is None or n <= hi), (name, n, lo, hi)


@pytest.mark.parametrize("style", LOCAL)
def test_200_keyless_listing_paths_carry_no_key_under_bearer(lens, style, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    shipped = {x.path for x in lp.load()[0]} - {OWN[style]}
    _, _, st = probe(lens, style, api_key=None, auth_header="bearer", intensity=1)
    keyless = [h for m, path, h, _ in st.log if m == "GET" and path in shipped]
    assert keyless and all("authorization" not in h for h in keyless)
    assert st.posts() and all(h.get("authorization") == f"Bearer {KEY}" for _, _, h, _ in st.posts())


# ---------------------------------------------------------------- further fixes
def test_m3_a_root_familys_host_is_never_cut():
    for style in LOCAL:
        for base in ("http://v1", "http://api", "https://v1/", "http://api:11434"):
            assert ep.request_base(base, style) == base.rstrip("/")
        assert ep.request_base("http://v1/api", style) == "http://v1"
        assert ep.request_base("http://api/v1/", style) == "http://api"
    c = ep.client_for("http://v1", "qwen", "ollama", KEY, Refuse(), auth_header="bearer")
    assert c._url("/api/chat") == "http://v1/api/chat"
    o = ep.credential_origin("http://v1", "ollama", KEY, auth_header="bearer")
    assert o["sent"] is True and o["host"] == "v1" and o["path_prefix"] == ""


def test_m1_gemini_without_model_names_a_failed_listing(lens):
    def refused(method, path, status, data):
        if method == "GET" and path.startswith("/v1beta/models?"):
            return 401, {"error": {"code": 401, "message": "API key not valid.", "status": "UNAUTHENTICATED"}}
        return status, data
    st = Stub("family-gemini", edit=refused)
    with pytest.raises(ep.NoModel, match=r"the listing answered HTTP 401: the key may be rejected; give --model"):
        lens.probe(url("gemini"), None, "gemini", transport=st, api_key=KEY, guardrails=False)
    assert st.posts() == [] and lens.store.list() == []
    assert ep.no_model_text("gemini") == ep.NO_MODEL_TEXT.format(style="gemini")


@pytest.mark.parametrize("style", LOCAL)
def test_m4_a_reprobe_without_the_header_plans_no_keyed_stage(lens, style, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    p, _, _ = probe(lens, style, api_key=None, auth_header="bearer", intensity=2)
    assert p.fields["deployment.auth_header_used"].value == "bearer"
    prep = lens.prepare_probe(url(style), MODELS[style], style, intensity=2, guardrails=False)
    assert ep.LP_STAGE_KEY not in [s.name for s in prep.stages]        # the client sends no key without the flag
    lo, hi = sum(s.requests_min for s in prep.stages), sum(s.requests_max for s in prep.stages)
    _, _, st = probe(lens, style, api_key=None, intensity=2)
    assert lo <= len(st.log) <= hi, (lo, len(st.log), hi)
    assert all(not ({"authorization", "x-api-key", "x-goog-api-key"} & set(h)) for _, _, h, _ in st.log)


def test_n4_drift_refusal_names_the_url():
    from modellens import drift
    assert "probe its URL again with --auth-header bearer" in drift.AUTH_NONE_STYLE_REFUSAL
