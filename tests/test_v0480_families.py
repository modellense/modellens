# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.48.0: five more API families (responses, gemini, ollama, tgi, llamacpp) through
`modellens/families.py`. Every request goes to the FAMILY_MODES stubs of scripts/test_server.py in process (no
listener, no network); openai/anthropic bodies stay pinned by their own goldens."""
from __future__ import annotations

import importlib.util
import json
import re
import sys
import time
import typing
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, families, hooks, hostinfo, schemas
from modellens.detectors import endpoint as ep
from modellens.hostinfo import rdap
from modellens.service import ModelLens
from test_v0420_hostinfo import Net, env  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "family-bodies-v0.48.0.json"
KEY = "sk-test-v0480-families-0123456789abcdef"
NEW = ("responses", "gemini", "ollama", "tgi", "llamacpp")
LOCAL = ("ollama", "tgi", "llamacpp")
BASES = {"responses": "/v1", "gemini": "/v1beta", "ollama": "", "tgi": "", "llamacpp": ""}
MODELS = {"responses": "gpt-5-mini", "gemini": "gemini-2.5-flash", "ollama": "qwen2.5:0.5b",
          "tgi": "Qwen2.5-0.5B-Instruct", "llamacpp": "qwen"}
SWITCH = {"responses": "reasoning", "gemini": "thinkingConfig", "ollama": "think"}


ROOT_PATHS = ("/api/version", "/api/ps", "/version")      # v0.56.0: keyless at the origin root

def _server():
    if "mll_test_server" not in sys.modules:
        spec = importlib.util.spec_from_file_location("mll_test_server", ROOT / "scripts" / "test_server.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["mll_test_server"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["mll_test_server"]


class Stub:
    """One family stub in process (or several, by path prefix); records every request; `edit(method, path, status,
    data)` may change a reply (a listing change in drift)."""

    def __init__(self, mode=None, routes=None, edit=None):
        from starlette.testclient import TestClient
        routes = routes or {"": mode}
        self.clients = [(p, TestClient(_server().make_stub_app(mode=m))) for p, m in
                        sorted(routes.items(), key=lambda x: -len(x[0]))]
        self.log: list[tuple] = []
        self.edit = edit

    def __call__(self, method, url, headers, body, **kw):
        assert url.startswith("http://testserver"), url
        path = url[len("http://testserver"):]
        self.log.append((method, path, {k.lower(): v for k, v in (headers or {}).items()}, body))
        c = next(c for p, c in self.clients if path.startswith(p))
        r = c.request(method, path, headers=headers, json=body, follow_redirects=False)
        raw, cut = ep.read_capped([r.content])
        status, data = r.status_code, ep.parse_body(raw, cut)
        if self.edit is not None:
            status, data = self.edit(method, path, status, data)
        return status, {k.lower(): v for k, v in r.headers.items()}, data

    def posts(self):
        return [x for x in self.log if x[0] == "POST"]


class Refuse:
    """A transport that fails the test if anything is sent."""

    def __call__(self, *a, **kw):
        raise AssertionError("a request was sent")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")


@pytest.fixture
def lens(tmp_path):
    z = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield z
    z.close()


def url(style):
    return "http://testserver" + BASES[style]


def probe(lens, style, mode=None, model="", **kw):
    kw.setdefault("guardrails", False)
    kw.setdefault("api_key", KEY)
    st = Stub(mode or f"family-{style}")
    p, det = lens.probe(url(style), MODELS[style] if model == "" else model, style, transport=st, **kw)
    return p, det, st


def invoke(tmp_path, *args, env=None):
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args], env=env)


# ---------------------------------------------------------------- pins
def test_styles_are_one_table():
    assert families.STYLES == ("openai", "anthropic", "responses", "gemini", "ollama", "tgi", "llamacpp")
    assert ep.STYLES == families.STYLES
    lit = typing.get_args(schemas.Target.model_fields["api_style"].annotation)
    assert set(a for x in lit for a in (typing.get_args(x) or (x,)) if isinstance(a, str)) == set(families.STYLES)
    for path in (("probe",),):
        cmd = cli.main
        for p in path:
            cmd = cmd.commands[p]
        style = next(o for o in cmd.params if o.name == "style")
        assert list(style.type.choices) == list(families.STYLES), path
    assert families.MAX_LISTED == ep.MAX_MODELS
    assert families.THINKING_STYLES == ("anthropic", "responses", "gemini", "ollama")


def test_no_silent_openai_fallback():
    """R1: `style != "anthropic"` treats every other style as OpenAI. Each place left is reviewed (a family branch runs
    before it, or the rule is right for responses as well)."""
    allowed = {"modellens/detectors/endpoint.py": 5}   # model_not_found (after fam.not_found), check_auth_header (after
    # gemini's refusal), chat_url_base (api_style openai/None only), _list_models (after the family listing),
    # probe_stages (after the family's page cap)
    found = {}
    for f in sorted((ROOT / "modellens").rglob("*.py")):
        n = len(re.findall(r'!= "anthropic"|"anthropic" !=', f.read_text()))
        if n:
            found[str(f.relative_to(ROOT))] = n
    assert found == allowed


# ---------------------------------------------------------------- 1: bodies
def test_1_family_bodies_match_the_golden():
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        import family_bodies_capture as cap
    finally:
        sys.path.remove(str(ROOT / "tests"))
    golden = json.loads(GOLDEN.read_text())
    got = json.loads(json.dumps(cap.capture()))
    assert got["cases"] == golden["cases"]
    assert got["probes"] == golden["probes"]


def test_1_responses_bodies_carry_store_false_and_at_least_16_tokens():
    golden = json.loads(GOLDEN.read_text())
    bodies = [x["body"] for k, v in golden["probes"].items() if k.startswith("family-responses") for x in v
              if x["method"] == "POST"] + [v[0]["body"] for k, v in golden["cases"].items() if k.startswith("responses")]
    assert bodies and all(b["store"] is False and b["max_output_tokens"] >= 16 for b in bodies)


# ---------------------------------------------------------------- 2: a probe per family
@pytest.mark.parametrize("style", NEW)
def test_2_probe_per_family(lens, style):
    prep = lens.prepare_probe(url(style), MODELS[style], style, api_key=KEY, guardrails=True, intensity=1)
    lo = sum(s.requests_min for s in prep.stages)
    hi = sum(s.requests_max for s in prep.stages if s.requests_max is not None)
    p, det, st = probe(lens, style, guardrails=True, intensity=1)
    assert lo <= len(st.log) <= hi, (lo, len(st.log), hi)
    f = p.fields
    assert f["training.knowledge_cutoff"].value == "October 2023"
    assert "guardrails.categories_refused" in f or "guardrails.refusal_rate" in f
    assert f["deployment.reply_models"].value["replies"] > 0
    assert f.get("deployment.timing") is not None
    assert p.target.api_style == style
    # v0.56.0: a base with a path also gets three keyless GETs at the origin root; never with any credential
    root = [h for _, path, h, _ in st.log if path in ROOT_PATHS]
    assert all(not ({k.lower() for k in h} & {"authorization", "x-api-key", "x-goog-api-key"}) for h in root)
    hdrs = [h for _, path, h, _ in st.log if path not in ROOT_PATHS]
    if style == "gemini":
        assert all(h.get("x-goog-api-key") == KEY and "authorization" not in h for h in hdrs)
        assert all("key=" not in path for _, path, _, _ in st.log)
    elif style in LOCAL:
        assert all("authorization" not in h and "x-api-key" not in h for h in hdrs)
        assert f["deployment.auth_header_used"].value == "none"
    else:
        assert all(h.get("authorization") == f"Bearer {KEY}" for h in hdrs)
    # D8: none of the skipped stages ran
    assert not any(path.startswith(("/generation", "/providers")) or "/endpoints" in path for _, path, _, _ in st.log)


# ---------------------------------------------------------------- 3: D6 thinking retries
@pytest.mark.parametrize("style", ("responses", "gemini", "ollama"))
def test_3_thinking_switch_retry(lens, style):
    p, _, st = probe(lens, style, mode=f"family-{style}-thinking")
    assert p.fields["deployment.thinking_default"].value == "thinks by default; disabled for probes"
    assert p.fields["training.knowledge_cutoff"].value == "October 2023"
    switched = [b for _, _, _, b in st.posts() if SWITCH[style] in json.dumps(b)]
    assert switched, "the switch was never sent"


def test_3_gemini_switch_refused_takes_the_second_step(lens):
    p, _, st = probe(lens, "gemini", mode="family-gemini-thinking-always")
    assert p.fields["deployment.thinking_default"].value.startswith("thinks by default; cannot be disabled")
    assert p.fields["training.knowledge_cutoff"].value == "October 2023"


def test_3_sampling_check_body_carries_no_switch():
    golden = json.loads(GOLDEN.read_text())["probes"]
    for mode in ("family-responses-thinking", "family-gemini-thinking", "family-ollama-thinking"):
        posts = [x["body"] for x in golden[mode] if x["method"] == "POST"]
        first = posts[0]
        style = mode.split("-")[1]
        assert SWITCH[style] not in json.dumps(first), mode


# ---------------------------------------------------------------- 4, 5: D3 transcripts, D7 single-model servers
@pytest.mark.parametrize("style", ("tgi", "llamacpp"))
def test_4_transcript_and_stop_list(lens, style, tmp_path):
    p, _, st = probe(lens, style)
    for _, _, _, b in st.posts():
        text = b.get("inputs") if style == "tgi" else b.get("prompt")
        stop = (b.get("parameters") or {}).get("stop") if style == "tgi" else b.get("stop")
        assert text.startswith(("User: ", "System: ")) and text.endswith("\n\nAssistant:") and stop == ["\nUser:"]
    r = invoke(tmp_path, "show", p.id)
    assert r.exit_code == 0, r.output
    assert "note:" in r.stdout and "completion API" in r.stdout


@pytest.mark.parametrize("style,served", [("tgi", "Qwen2.5-0.5B-Instruct"),
                                          ("llamacpp", "qwen2.5-0.5b-instruct-q4_k_m.gguf")])
def test_5_single_model_server_without_model(lens, style, served, tmp_path):
    p, det, st = probe(lens, style, model=None)
    assert p.fields["identity.name"].value.lower().startswith("qwen2.5-0.5b-instruct")
    assert served in json.dumps([x.value for x in p.evidence], default=str)
    blob = (tmp_path / "db.sqlite").read_bytes()
    assert b"/data/models" not in blob and b"/home/user/models" not in blob and b"/models/qwen" not in blob


def test_5_a_different_model_is_a_note_never_a_refusal(lens):
    p, det, st = probe(lens, "tgi", model="some-other-model")
    assert p.id and len(st.posts()) > 0


# ---------------------------------------------------------------- 6: D8 refusals, before any request
@pytest.mark.parametrize("style", NEW)
@pytest.mark.parametrize("extra", [["--route-pref", "strict-privacy"], ["--media", "image-in"]])
def test_6_probe_refusals_exit_2(tmp_path, monkeypatch, style, extra):
    monkeypatch.setattr(ep, "requests_transport", Refuse())
    r = invoke(tmp_path, "probe", url(style), "--style", style, "--model", MODELS[style], *extra,
               env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2, r.output
    assert style in r.output


@pytest.mark.parametrize("style", ("gemini", "ollama"))
def test_6_chat_attach_refused(lens, style, tmp_path, monkeypatch):
    p, _, _ = probe(lens, style)
    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    monkeypatch.setattr(ep, "requests_transport", Refuse())
    r = invoke(tmp_path, "chat", p.id, "-m", "hi", "--attach", str(img), "--no-log", env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2, r.output
    assert style in r.output


@pytest.mark.parametrize("model", ["models/..", "..", "a/b", "x" * 129, "bad id"])
def test_6_gemini_model_ids_checked(lens, model):
    with pytest.raises(families.FamilyRefused):
        lens.prepare_probe(url("gemini"), model, "gemini", api_key=KEY)


def test_6_unknown_style_refused(lens):
    with pytest.raises(families.FamilyRefused, match="unknown API style"):
        lens.prepare_probe("http://testserver/v1", "m", "vertex", api_key=KEY)


# ---------------------------------------------------------------- 7: chat, evaluate, drift
@pytest.mark.parametrize("style", ("gemini", "ollama"))
def test_7_chat_one_turn(lens, style, tmp_path, monkeypatch):
    p, _, _ = probe(lens, style)
    st = Stub(f"family-{style}")
    monkeypatch.setattr(ep, "requests_transport", st)
    r = invoke(tmp_path, "chat", p.id, "-m", "hi", "--no-log", "--auth", "key" if style in ("responses", "gemini") else "auto", env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "Blue" and len(st.log) == 1


@pytest.mark.parametrize("style", ("responses", "llamacpp"))
def test_7_evaluate(lens, style, monkeypatch):
    p, _, _ = probe(lens, style)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    st = Stub(f"family-{style}")
    # v0.69.1: `testserver` over plain http is a LAN name, so its key is asked for
    out = lens.evaluate(p.id, "arith-smoke", max_tokens=64, transport=st, auth="key" if style == "responses" else "auto")
    assert out and len(st.posts()) >= 1
    assert all(path == BASES[style] + families.get(style).chat_path(MODELS[style]) for _, path, _, _ in st.posts())


@pytest.mark.parametrize("style", ("gemini", "ollama"))
def test_7_drift_listing_change_and_not_served(lens, style):
    p, _, _ = probe(lens, style)
    r = lens.drift(p.id, transport=Stub(f"family-{style}"), api_key=KEY)
    assert r.code == 0, r

    def more(method, path, status, data):
        if method == "GET" and isinstance(data, dict) and "models" in data:
            extra = {"name": "models/brand-new"} if style == "gemini" else {"name": "brand-new:latest"}
            data = {**data, "models": data["models"] + [extra]}
        return status, data
    r = lens.drift(p.id, transport=Stub(f"family-{style}", edit=more), api_key=KEY)
    assert r.code == 0 and r.listing_info.get("added", 0) >= 1, r
    r = lens.drift(p.id, transport=Stub(f"family-{style}-retired"), api_key=KEY)
    assert r.code == 4, r


def test_7_mixed_drift_all(tmp_path, monkeypatch):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    routes = {"/v1beta": "family-gemini", "/api": "family-ollama", "": None}
    try:
        lz.probe("http://testserver/v1", "qwen2.5-0.5b-instruct", "openai", api_key=KEY, guardrails=False, transport=Stub(routes=routes))
        for style in ("gemini", "ollama"):
            lz.probe(url(style), MODELS[style], style, api_key=KEY, guardrails=False,
                     transport=Stub(routes=routes))
    finally:
        lz.close()
    st = Stub(routes=routes)
    monkeypatch.setattr(ep, "requests_transport", st)
    r = invoke(tmp_path, "drift", "--all", "--auth", "key", env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    paths = {path for _, path, _, _ in st.log}
    assert any(x.startswith("/v1beta/") for x in paths) and "/api/tags" in paths and "/v1/models" in paths


# ---------------------------------------------------------------- 8: reply parsers never raise
HOSTILE = [None, 1, "x", [], {}, [1, 2], {"candidates": "x"}, {"output": [None, 1, {"content": "x"}]},
           {"choices": None}, {"message": []}, {"message": {"content": 5}}, {"generated_text": ["a"]},
           [{"generated_text": None}], {"content": {"a": 1}}, {"models": [None, {"name": 5}]}, {"data": "x"},
           {"usage": "x", "usageMetadata": [], "prompt_eval_count": "9", "tokens_evaluated": -1},
           {"error": {"message": ["x"]}}, {"x" * 10: "y" * (1 << 20)}, {"model_id": "a" * 300000}]


def _deep(n):
    d: object = "x"
    for _ in range(n):
        d = {"candidates": [d], "output": [d]} if n < 30 else [d]
    return d


@pytest.mark.parametrize("style", NEW)
def test_8_hostile_bodies_never_raise(style):
    fam = families.get(style)
    t0 = time.monotonic()
    for data in HOSTILE + [_deep(20), _deep(900), "y" * (8 << 20)]:
        fam.parse(data)
        fam.usage(data, {"x-prompt-tokens": "nan"})
        fam.prompt_count(data)
        fam.output_tokens(data)
        fam.served(data)
        fam.blocked(data)
        fam.not_found(404, data, "m")
        fam.listing_page(data)
        ep.record_usage(data, style, {})
    assert time.monotonic() - t0 < 5


# ---------------------------------------------------------------- 10: backlog 194, 195
def test_10_194_rows_of_reader_2_are_asked_again():
    assert rdap.READER == 3
    assert hostinfo._current({"reader": 3}) and not hostinfo._current({"reader": 2})


def test_10_195_bootstrap_stage_cut_is_cut(env, monkeypatch):  # noqa: F811
    real = hostinfo.spans

    def spans(*a, **kw):
        return {k: ((0, 0) if k == "rdap bootstrap" else v) for k, v in real(*a, **kw).items()}
    monkeypatch.setattr(hostinfo, "spans", spans)
    with hooks.command("probe", None):
        hd = hostinfo.probe_lookup(["api.example.com"], transport=Net())
    assert hd["status"] == "cut", hd


# ---------------------------------------------------------------- 11: plan-only documents
@pytest.mark.parametrize("style", NEW)
def test_11_plan_only_document(tmp_path, monkeypatch, style):
    monkeypatch.setattr(ep, "requests_transport", Refuse())
    r = invoke(tmp_path, "probe", url(style), "--style", style, "--model", MODELS[style], "--plan-only", "--json",
               env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    t = doc["targets"][0]
    cred = t["credentials"]
    if style in LOCAL:
        assert cred["sent"] is False and "bearer" in cred["reason"]
    else:
        assert cred["sent"] is True and cred["header"] == ("x-goog-api-key" if style == "gemini" else "authorization: bearer")
    names = [s["name"] for s in t["stages"]]
    assert "models" in names and "identity" in names
    assert "tokenizer" not in names
    assert KEY not in r.stdout


def test_11_stored_route_pref_never_reaches_a_family_body(lens):
    from modellens.refine import rebuild
    from modellens.schemas import Evidence
    p, _, _ = probe(lens, "gemini")
    p.evidence.append(Evidence(field="deployment.route_pref_used", value={"provider": {"order": ["acme"]}},
                               confidence=0.9, source="endpoint:route_pref"))
    lens.store.save(rebuild(p))
    _, _, st = probe(lens, "gemini")
    assert all("provider" not in (b or {}) for _, _, _, b in st.posts())


# ---------------------------------------------------------------- 12: R3 credential reach
@pytest.mark.parametrize("style", LOCAL)
def test_12_local_families_send_no_key_unless_bearer(lens, style, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    _, _, st = probe(lens, style, api_key=None)
    assert all("authorization" not in h for _, _, h, _ in st.log)
    _, _, st = probe(lens, style, api_key=None, auth_header="bearer")
    assert all(h.get("authorization") == f"Bearer {KEY}" for _, _, h, _ in st.log)


def test_12_gemini_refuses_auth_header(lens):
    with pytest.raises(ep.AuthHeaderError, match="x-goog-api-key"):
        lens.prepare_probe(url("gemini"), MODELS["gemini"], "gemini", api_key=KEY, auth_header="bearer")


# ----------------------------------------------------------------: one style's result never lands on another's profile
def test_m1_not_served_never_lands_on_a_profile_of_another_style(lens):
    from modellens.service import NotServed
    from modellens.schemas import ModelProfile, Target
    other = ModelProfile(id="0a1b2c3d4e5f", target=Target(kind="endpoint", location=url("gemini"),
                                                          model_hint=MODELS["gemini"], api_style="openai"))
    lens.store.save(other)
    with pytest.raises(Exception) as ei:
        probe(lens, "gemini", mode="family-gemini-retired")
    assert not isinstance(ei.value, NotServed)          # no gemini profile is known: the error itself
    assert lens.store.get(other.id).get("deployment.model_status") is None
    p, _, _ = probe(lens, "gemini")    # now a gemini profile exists beside the openai one
    with pytest.raises(NotServed):
        probe(lens, "gemini", mode="family-gemini-retired")
    assert lens.store.get(p.id).get("deployment.model_status") is not None
    assert lens.store.get(other.id).get("deployment.model_status") is None


def test_m1_a_lookup_without_a_style_never_returns_a_family_profile(lens):
    from modellens.schemas import ModelProfile, Target
    fam = ModelProfile(id="1a1b2c3d4e5f", target=Target(kind="endpoint", location=url("ollama"),
                                                        model_hint=MODELS["ollama"], api_style="ollama"))
    lens.store.save(fam)
    assert lens.store.find_by_target("endpoint", url("ollama"), MODELS["ollama"]) is None
    assert lens.store.find_by_target("endpoint", url("ollama"), MODELS["ollama"], api_style="ollama").id == fam.id


def test_m3_gemini_block_reason_printed_only_as_an_enum():
    g = families.FAMILIES["gemini"] if hasattr(families, "FAMILIES") else None
    assert g is not None
    ok = g._parse({"promptFeedback": {"blockReason": "SAFETY"}})
    bad = g._parse({"promptFeedback": {"blockReason": "sk-ant-secret-looking text " * 3}})
    assert "SAFETY" in ok.blocked_by and "other" in bad.blocked_by and "secret" not in bad.blocked_by
