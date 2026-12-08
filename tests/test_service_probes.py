# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.16.0: service probes."""
from __future__ import annotations

import copy
import json
import os
import re
import time
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, service_probes as sp
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI
from root_paths_off import _pre_0560_root_paths  # noqa: F401,E402  (recorded exception v0.56.0)

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:1/v1"
KEY = "sk-testkey-0123456789abcdefgh"
DEPRECATED = {"type": "error", "error": {"type": "invalid_request_error",
                                         "message": "`temperature` is deprecated for this model."}}


def doc():
    return yaml.safe_load(sp.FILE.read_text())


def lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


# ---------------------------------------------------------------- 12: the bundled file

def test_12_bundled_file_validates_and_marks_every_match():
    spec = sp.load()
    assert spec.matches and spec.probes
    for m in spec.matches:
        assert (m.verified is None) != (m.unverified is False)
        if m.verified:
            assert sp.VERIFIED_RE.fullmatch(m.verified), m.id        # v0.21.0: subfolders of tests/fixtures/fld/ too
            assert (ROOT / m.verified).is_file(), m.id
        else:
            assert m.source, m.id          # an unverified shape says where it comes from


@pytest.mark.quiet
def test_m8_every_bundled_regex_is_fast_on_64k_adversarial_text():
    spec = sp.load()
    nasty = ["a" * 65536, '{"error":{' + '"x":' * 16000, "\x00" * 65536, ("anthropic-" * 7000)[:65536]]
    for m in spec.matches:
        for rx in [m.body, m.status, *[k for k, _ in m.headers], *[v for _, v in m.headers]]:
            if rx is None:
                continue
            for t in nasty:
                t0 = time.perf_counter()
                rx.search(t)
                assert time.perf_counter() - t0 < 1.0, (m.id, rx.pattern)


# ---------------------------------------------------------------- 13: adversarial file inputs

def mutate(fn):
    d = doc()
    fn(d)
    return d


def probe_with(**kw):
    def f(d):
        d["probes"].append({"id": "bad", "method": "GET", "path": "/x", "cost": "free", "rarity": 2, **kw})
    return f


def match_with(**kw):
    def f(d):
        base = {"id": "badm", "kind": "match", "probes": ["models"], "body": "x", "fields": {"service": "X"},
                "confidence": 0.5, "unverified": True, "source": "test"}
        base.update(kw)
        d["matches"].append({k: v for k, v in base.items() if v is not None})
    return f


@pytest.mark.parametrize("fn", [
    probe_with(path="../x"), probe_with(path="/a/../x"), probe_with(path="//host/x"), probe_with(path="http://x/y"),
    probe_with(path="/a@b"), probe_with(path="/a\\b"), probe_with(path="/a#b"), probe_with(path="/a\x07b"),
    probe_with(path="/é"), probe_with(path="/%2e%2e/x"), probe_with(path="/a;b"), probe_with(path="x"),
    probe_with(path="/{other}"), probe_with(method="PUT"), probe_with(method="DELETE"),
    probe_with(method="POST", path="/models", body={}), probe_with(method="POST", path="{chat}", body={"x": "y" * 5000}),
    probe_with(method="POST", path="{chat}", body={"max_tokens": 5}, cost="tokens"),
    probe_with(method="POST", path="{chat}", body={"messages": []}, cost="free"),
    probe_with(rarity=10), probe_with(rarity=-1), probe_with(rarity=True), probe_with(rarity=0),
    probe_with(cost="cheap"), probe_with(extra=1), probe_with(when={"api_style": "grpc"}),
    lambda d: d["probes"].append(dict(d["probes"][2])),                     # duplicate id
    lambda d: d["probes"].append({"id": "r", "reuse": "elsewhere", "rarity": 0}),
    match_with(body="("), match_with(unverified=None), match_with(verified="tests/fixtures/fld/x.json"),
    match_with(fields={"password": "x"}), match_with(fields={}), match_with(body="(a)", fields={"service": "$3"}),
    match_with(fields={"service": "$<nope>"}), match_with(kind="maybe"), match_with(confidence=1.5),
    match_with(confidence=True), match_with(probes=["nope"]), match_with(probes=[]), match_with(extra=1),
    match_with(headers={"(": "x"}), match_with(status="[0-"),
    lambda d: d.update(version=2), lambda d: d.update(extra=1),
])
def test_13_bad_files_are_refused(tmp_path, fn):
    p = tmp_path / "sp.yaml"
    p.write_text(yaml.safe_dump(mutate(fn), allow_unicode=True))
    with pytest.raises(sp.SignatureFileError):
        sp.load(p)


def test_13_file_size_limit(tmp_path):
    p = tmp_path / "sp.yaml"
    p.write_text(sp.FILE.read_text() + "#" * (256 * 1024))
    with pytest.raises(sp.SignatureFileError):
        sp.load(p)


def test_13_bad_file_fails_before_any_request(tmp_path, monkeypatch):
    p = tmp_path / "sp.yaml"
    p.write_text("version: 1\nprobes: [{id: x}]\nmatches: []\n")
    monkeypatch.setattr(sp, "FILE", p)
    api = FakeAPI()
    with pytest.raises(sp.SignatureFileError):
        lens(tmp_path).probe(URL, "m", transport=api, intensity=2)
    assert api.log == []


# ---------------------------------------------------------------- B2: URL building

@pytest.mark.parametrize("base,path,model,want", [
    ("http://h:1/v1", "/models/{model}", "gpt-4o", "http://h:1/v1/models/gpt-4o"),
    ("http://h:1/v1", "/models/{model}", "../../x", "http://h:1/v1/models/..%2F..%2Fx"),
    ("http://h:1/v1?api-key=K", "/mll-service-probe-not-found", None, "http://h:1/v1/mll-service-probe-not-found"),
    ("https://api.anthropic.com", "/models/{model}", "claude a", "https://api.anthropic.com/v1/models/claude%20a"),
])
def test_b2_urls_stay_under_the_base(base, path, model, want):
    style = "anthropic" if "anthropic" in base else "openai"
    assert sp.build_url(base, style, path, model) == want


@pytest.mark.parametrize("model", ["..", ".", "..."])
def test_b2_dot_model_ids_are_never_sent(model):
    with pytest.raises(ValueError):
        sp.build_url("http://h:1/v1", "openai", "/models/{model}", model)


def test_b2_encoded_dots_stay_encoded():
    url = sp.build_url("http://h:1/v1", "openai", "/models/{model}", "%2e%2e")
    assert url == "http://h:1/v1/models/%252e%252e" and ep.under_base("http://h:1/v1", url)


@pytest.mark.parametrize("base,url,ok", [("http://h:1/v1", "http://h:1/v1/x", True), ("http://h:1/v1", "http://h:1/v1", True),
                                          ("http://h:1/v1", "http://h:1/v1evil/x", False),
                                          ("http://h:1/v1", "http://h:1/v1/../x", False),
                                          ("http://h:1/v1", "http://h:2/v1/x", False),
                                          ("http://h:1/v1", "https://h:1/v1/x", False),
                                          ("http://h:1/v1", "http://H:1/v1/x", True)])
def test_r2_under_base_by_segment(base, url, ok):
    assert ep.under_base(base, url) is ok


# ---------------------------------------------------------------- 14: intensity 0 changes nothing

def test_14_intensity_0_sends_nothing_extra_and_stores_nothing_on_no_match(tmp_path):
    a, b = FakeAPI(), FakeAPI()
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    p0, d0 = lens(tmp_path / "a").probe(URL, "gpt-4o-2024-08-06", transport=a)
    p1, d1 = lens(tmp_path / "b").probe(URL, "gpt-4o-2024-08-06", transport=b, intensity=0)
    assert [x[:3] for x in a.log] == [x[:3] for x in b.log]
    assert not any(k.startswith(("deployment.service", "identity.generation")) for k in p1.fields)


# ---------------------------------------------------------------- 15: intensity selects by rarity

def _count(intensity, style):
    spec = sp.load()
    return sum(1 for q in spec.probes if not q.reuse and q.rarity <= intensity and q.auth != "none"   # v0.21.0: the
               and (not q.when or q.when.get("api_style") in (None, style))           # keyless stage is its own
               and "listing_shape" not in q.when)          # v0.27.0: so is the data policy stage


class ProbeAPI(FakeAPI):
    """FakeAPI that also answers service probes: 404 for unknown GET paths, 400 for bodies without messages, 404 for
    an unknown model."""
    def __call__(self, method, url, headers, body):
        if method == "GET" and not url.endswith("/models"):
            self.log.append((method, url, body))
            return 404, {}, {"error": {"message": "not found", "type": "invalid_request_error"}}
        if method == "POST" and (not body or "messages" not in body):
            self.log.append((method, url, body))
            return 400, {}, {"error": {"message": "messages required", "type": "invalid_request_error"}}
        if body and body.get("model") == "mll-no-such-model-0":
            self.log.append((method, url, body))
            return 404, {}, {"error": {"message": "model not found", "type": "invalid_request_error"}}
        return super().__call__(method, url, headers, body)


def _service_requests(log):
    return [(m, u, json.dumps(b, sort_keys=True)) for m, u, b in log
            if (m == "GET" and not u.endswith("/models")) or (m == "POST" and (not b or "messages" not in b))
            or (b and b.get("model") == "mll-no-such-model-0")]


@pytest.mark.parametrize("intensity", [0, 1, 2, 3, 4, 8, 9])
def test_15_intensity_sends_probes_by_rarity_once_each(tmp_path, intensity):
    api = ProbeAPI()
    lens(tmp_path).probe(URL, "gpt-4o-2024-08-06", transport=api, guardrails=False, intensity=intensity)
    sent = _service_requests(api.log)
    assert len(sent) == _count(intensity, "openai") == len(set(sent))


def test_15_when_api_style_skips_probes(tmp_path):
    d = doc()
    d["probes"].append({"id": "anth_only", "method": "GET", "path": "/anth", "cost": "free", "rarity": 1,
                        "when": {"api_style": "anthropic"}})
    spec = sp.validate(d)
    assert "anth_only" not in [q.id for q in sp.select(spec, 9, "openai", [])]
    assert "anth_only" in [q.id for q in sp.select(spec, 9, "anthropic", [])]


def test_15_plan_line_names_the_stage(tmp_path, monkeypatch):
    monkeypatch.setattr(ep, "requests_transport", ProbeAPI())
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: True, raising=False)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.db"), "probe", URL, "--model", "m", "--no-guardrails",
                                      "--intensity", "3"])
    assert r.exit_code == 0, r.output
    assert f"service probes {_count(3, 'openai')}" in r.stderr.splitlines()[0]


# ---------------------------------------------------------------- 16, 17: matching

def reply(status=200, headers=None, text=""):
    return {"method": "GET", "path": "/x", "status": status, "headers": headers or {}, "text": text}


def spec_of(*matches):
    d = {"version": 1, "probes": [{"id": "models", "reuse": "models", "rarity": 0}], "matches": list(matches)}
    return sp.validate(d)


def M(**kw):
    base = {"id": "m1", "kind": "match", "probes": ["models"], "fields": {"service": "X"}, "confidence": 0.9,
            "verified": "tests/fixtures/fld/claude-v0.13.1.json"}
    base.update(kw)
    return base


def test_16_and_of_conditions_and_groups():
    s = spec_of(M(status="^200$", headers={"^server$": "^vllm"}, body=r'"owned_by":"(\w+)","root":"(?P<root>\w+)"',
                  fields={"service": "S-$1", "server": "$<root>"}))
    hit = sp.match_all(s, {"models": [reply(200, {"Server": "vllm/1"}, '{"owned_by":"zz","root":"rr"}')]})
    assert {(e.field, e.value) for e in hit.evidence} >= {("deployment.service", "S-zz"), ("deployment.server", "rr")}
    miss = sp.match_all(s, {"models": [reply(404, {"server": "vllm/1"}, '{"owned_by":"zz","root":"rr"}')]})
    assert miss.evidence == []


def test_16_header_name_case_and_64k_cut():
    s = spec_of(M(headers={"^x-thing$": "."}, body="NEEDLE"))
    assert sp.match_all(s, {"models": [reply(200, {"X-Thing": "1"}, "NEEDLE")]}).evidence
    assert not sp.match_all(s, {"models": [reply(200, {"x-thing": "1"}, "a" * 65536 + "NEEDLE")]}).evidence


def test_16_softmatch_then_match_and_caps():
    s = spec_of(M(id="soft", kind="softmatch", body="a", fields={"service": "Family"}, confidence=0.9),
                M(id="hard", body="ab", fields={"service": "Exact"}, confidence=0.8),
                M(id="unv", body="ab", fields={"gateway": "G"}, confidence=0.9, verified=None, unverified=True,
                  source="docs"))
    r = sp.match_all(s, {"models": [reply(text="ab")]})
    by = {(e.field, e.source): e for e in r.evidence}
    assert by[("deployment.service", "sigprobe:soft")].confidence == 0.5
    assert by[("deployment.service", "sigprobe:hard")].confidence == 0.8
    assert by[("deployment.gateway", "sigprobe:unv")].confidence == 0.3
    assert "unverified signature" in by[("deployment.gateway", "sigprobe:unv")].note
    assert r.summary.startswith("matched hard")
    assert "softmatch soft" in r.summary


def test_16_extracted_values_scrubbed_and_cut():
    s = spec_of(M(body=r'"v":"([^"]*)"', fields={"service": "$1"}))
    r = sp.match_all(s, {"models": [reply(text=json.dumps({"v": KEY + "x" * 300}, separators=(",", ":")))]})
    v = r.evidence[0].value
    assert KEY not in v and len(v) <= 120


def test_m8_canonical_text_cases():
    assert ep.canonical_text({"b": 1, "a": "é"}) == '{"b":1,"a":"é"}'
    assert ep.canonical_text({"_text": "404 page not found"}) == "404 page not found"


def test_17_temperature_deprecated_gives_generation_but_range_error_does_not():
    spec = sp.load()
    r = sp.match_all(spec, {"first_chat": [reply(400, {}, ep.canonical_text(DEPRECATED))]})
    gen = [e for e in r.evidence if e.field == "identity.generation"]
    assert gen and gen[0].value == "Claude 4.7 or later" and gen[0].confidence <= 0.3
    rng = {"type": "error", "error": {"type": "invalid_request_error", "message": "temperature: must be between 0 and 1"}}
    r2 = sp.match_all(spec, {"first_chat": [reply(400, {}, ep.canonical_text(rng))]})
    assert not [e for e in r2.evidence if e.field == "identity.generation"]


def test_b1_rejected_attempt_is_reused_as_first_chat(tmp_path):
    def api(method, url, headers, body):
        if url.endswith("/models"):
            return 200, {}, {"data": [{"id": "claude-haiku-5-5", "type": "model"}]}
        if body and "temperature" in body:
            return 400, {}, DEPRECATED
        return 200, {}, {"model": "claude-haiku-5-5", "type": "message", "stop_reason": "end_turn",
                         "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 5, "output_tokens": 1}}
    p, _ = lens(tmp_path).probe("http://127.0.0.1:1", "claude-haiku-5-5", "anthropic", transport=api, guardrails=False)
    assert p.fields["identity.generation"].value == "Claude 4.7 or later"
    assert p.fields["deployment.service"].value == "Anthropic-style API"
    assert "sigprobe:claude-temperature-deprecated" in p.fields["identity.generation"].sources


def test_m6_service_fields_latest_wins(tmp_path):
    from modellens import refine
    for f in ("deployment.service", "deployment.gateway", "deployment.service_probe", "identity.generation"):
        assert f.startswith(refine.LATEST_WINS)


# ---------------------------------------------------------------- 19: contribution bundles (M9)

PLANTS = {"key": KEY, "email": "jane.doe@example.org", "ipv4": "203.0.113.7", "ipv6": "2001:db8::1",
          "aws": "AKIAABCDEFGHIJKLMNOP", "google": "AIza" + "B" * 35,
          "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
          "org": "org-AbCdEf123456", "proj": "proj_ZyXwVu987654", "home": "/Users/janedoe/models/m",
          "host": "gpu-box.internal.example"}


def planted_api(method, url, headers, body):
    t = " ".join(PLANTS.values())
    if body and "messages" in body and body.get("model") != "mll-no-such-model-0":
        return FakeAPI()(method, url, headers, body)
    if url.endswith("/models"):
        return 200, {"set-cookie": "s=1", "openai-organization": PLANTS["org"], "server": "x"}, {
            "data": [{"id": "ft:gpt-4o:acme-corp:secret-proj:abc123"}, {"id": PLANTS["home"]}]}
    return 404, {"via": f"1.1 {PLANTS['host']}", "location": f"http://{PLANTS['host']}/x",
                 "x-request-id": "req_abc123XYZ", "authorization": f"Bearer {KEY}"}, {"error": {"message": t, "type": "x"}}


def test_19_bundle_is_scrubbed(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    out = tmp_path / "bundles"
    out.mkdir()
    with pytest.raises(ep.CredentialURLError):        # v0.43.3: a key in the query is refused before any request
        lens(tmp_path).probe(f"http://{PLANTS['host']}:8000/v1?api-key={KEY}", "m", transport=planted_api,
                             contribute=str(out), contributor="Tester")
    assert list(out.iterdir()) == []
    base = f"http://{PLANTS['host']}:8000/v1"
    p, d = lens(tmp_path).probe(base, "m", transport=planted_api, guardrails=False, intensity=2,
                                contribute=str(out), contributor="Tester")
    (f,) = list(out.iterdir())
    assert (f.stat().st_mode & 0o777) == 0o600
    text = f.read_text()
    for what, v in PLANTS.items():
        assert v not in text, what
    for bad in ("acme-corp", "secret-proj", "janedoe", "api-key", "set-cookie", "openai-organization"):
        assert bad not in text, bad
    b = json.loads(text)
    assert b["licence"] == "Apache-2.0" and b["contributor"] == "Tester" and b["collected"]["api_style"] == "openai"
    assert b["collected"]["model_reported"] == "m" and b["collected"]["host_class"] == "public"
    models = next(r for r in b["replies"] if r["probe"] == "models")
    assert models["models"]["count"] == 2 and "text" not in models


def test_m9_bundle_refused_if_scrub_misses(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_scrub_text", lambda text, ctx: text)       # a broken scrubber
    out = tmp_path / "b"
    out.mkdir()
    with pytest.raises(sp.BundleRefused):
        lens(tmp_path).probe(f"http://127.0.0.1:1/v1", "m", transport=planted_api, guardrails=False,
                             intensity=2, contribute=str(out))
    assert list(out.iterdir()) == []


def test_m9_bundle_never_overwrites(tmp_path, monkeypatch):
    out = tmp_path / "b"
    out.mkdir()
    monkeypatch.setattr(sp, "_bundle_name", lambda: "fixed.json")
    lens(tmp_path).probe(URL, "m", transport=FakeAPI(), guardrails=False, contribute=str(out))
    with pytest.raises(FileExistsError):
        lens(tmp_path).probe(URL, "m", transport=FakeAPI(), guardrails=False, contribute=str(out))


def test_19_cli_flags(tmp_path, monkeypatch):
    monkeypatch.setattr(ep, "requests_transport", ProbeAPI())
    out = tmp_path / "b"
    out.mkdir()
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.db"), "probe", URL, "--model", "m", "--no-guardrails",
                                      "--intensity", "2", "--contribute", str(out), "--contributor", "Me"])
    assert r.exit_code == 0, r.output
    assert len(list(out.iterdir())) == 1 and "contribution bundle written" in r.output


def test_unmatched_summary_suggests_a_bundle(tmp_path):
    def plain(method, url, headers, body):
        if method == "GET" and not url.endswith("/models"):
            return 404, {}, {"_text": "no such path here"}    # v0.21.0: Go's "404 page not found" is now softmatch nf-minimax
        return FakeAPI()(method, url, headers, body)
    p, _ = lens(tmp_path).probe(URL, "m", transport=plain, guardrails=False, intensity=2)
    assert p.fields["deployment.service_probe"].value.startswith("no signature matched")


def test_16_match_beats_softmatch_on_equal_confidence():
    s = spec_of(M(id="hard", body="a", fields={"service": "Exact"}, confidence=0.3),
                M(id="soft", kind="softmatch", body="a", fields={"service": "Family"}, confidence=0.3))
    r = sp.match_all(s, {"models": [reply(text="a")]})
    svc = [e for e in r.evidence if e.field == "deployment.service"]
    assert svc[-1].value == "Exact"          # latest-wins takes the last one


def test_fld_no_intensity_hint_at_9():
    s = spec_of(M(id="soft", kind="softmatch", body="a", fields={"service": "F"}))
    assert "--intensity" not in sp.match_all(s, {"models": [reply(text="a")]}, intensity=9).summary
    assert "--intensity 3" in sp.match_all(s, {"models": [reply(text="a")]}, intensity=0).summary
