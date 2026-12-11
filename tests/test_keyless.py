# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.21.0: keyless reconnaissance.

Signature tests read the bodies the owner recorded on 2026-11-20 (tests/fixtures/fld/records/keyless-models-2026-11-20/); listings
here are synthetic (same keys, invented values)."""
from __future__ import annotations

import gzip
import http.server
import json
import re
import threading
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
REC = ROOT / "tests/fixtures/fld/records/keyless-models-2026-11-20"
REC2 = ROOT / "tests/fixtures/fld/records/keyless-models-2026-11-21"           # status, headers and bodies
VERIFIED = "tests/fixtures/fld/records/keyless-models-2026-11-21/record.json"
URL = "http://127.0.0.1:1/v1"
KEY = "sk-test-0123456789abcdefghij"

# recorded body -> the one keyless rule that must match it (expected HTTP status for T5, as the re-capture will check)
EXPECTED = {
    "m_anthropic.txt": ("nokey-anthropic", 401), "m_deepseek.txt": ("nokey-deepseek", 401),
    "m_deepseek-anth.txt": ("nokey-deepseek", 401), "m_minimax.txt": ("nokey-minimax", 401),
    "m_minimaxi-cn.txt": ("nokey-minimax", 401), "m_zai.txt": ("nokey-zhipu", 401),
    "m_zai-coding.txt": ("nokey-zhipu", 401), "m_bigmodel-cn.txt": ("nokey-zhipu", 401),
    "m_moonshot.txt": ("nokey-moonshot", 401), "m_moonshot-cn.txt": ("nokey-moonshot", 401),
    "m_qwen-sg.txt": ("nokey-dashscope-bearer", 401), "m_qwen-us.txt": ("nokey-dashscope-bearer", 401),
    "m_qwen-bj.txt": ("nokey-dashscope-bearer", 401), "m_qwen-hk.txt": ("nokey-dashscope-hk", 401),
    "m_xai.txt": ("nokey-xai", 401), "m_cohere.txt": ("nokey-cohere", 401), "m_cerebras.txt": ("nokey-cerebras", 403),
    "m_mistral.txt": ("nokey-mistral", 401), "m_groq.txt": ("nokey-groq", 401), "m_fireworks.txt": ("nokey-fireworks", 401),
    "m_together.txt": ("nokey-together", 401), "m_together-xyz.txt": ("nokey-together", 401),
    "m_gemini.txt": ("nf-gemini", 404), "m_openrouter-anth.txt": ("nf-openrouter", 404),
    "m_minimax-anth.txt": ("nf-minimax", 404), "m_minimaxi-cn-anth.txt": ("nf-minimax", 404),
    "m_zai-anth.txt": ("nf-zhipu", 200), "m_moonshot-anth.txt": ("nf-moonshot", 404),
    "m_fireworks-anth.txt": ("nf-fireworks", 404),
}
# rule -> (recorded body, a near miss that must not match: changed code, changed phrase or an extra prefix)
NEAR_MISS = {
    "nokey-anthropic": ("m_anthropic.txt", [("authentication_error", "permission_error"), ("x-api-key", "x-api-token")]),
    "nokey-deepseek": ("m_deepseek.txt", [("Authentication Fails", "Authentication Failed"), ('{"error"', ' {"error"')]),
    "nokey-minimax": ("m_minimax.txt", [("(1004)", "(1005)"), ("authorized_error", "auth_error")]),
    "nokey-zhipu": ("m_zai.txt", [('"1001"', '"1002"'), ('{"error"', 'x{"error"')]),
    "nokey-moonshot": ("m_moonshot.txt", [("incorrect_api_key_error", "invalid_api_key_error")]),
    "nokey-dashscope-bearer": ("m_qwen-sg.txt", [("YOUR_KEY). ", "YOUR_KEY), or "), ('"param":null', '"param":"x"')]),
    "nokey-dashscope-hk": ("m_qwen-hk.txt", [("InvalidApiKey", "InvalidKey"), ("No API-key provided.", "No key.")]),
    "nokey-xai": ("m_xai.txt", [("no-credentials", "bad-credentials")]),
    "nokey-cohere": ("m_cohere.txt", [("no api key supplied", "no key supplied"), ('{"id"', 'x{"id"')]),
    "nokey-cerebras": ("m_cerebras.txt", [("Not authenticated", "Not authorised"), ('{"detail"', ' {"detail"')]),
    "nokey-mistral": ("m_mistral.txt", [("Invalid API Key", "Invalid Key")]),
    "nokey-groq": ("m_groq.txt", [("invalid_api_key", "invalid_key"), ('"Invalid API Key"', '"Bad API Key"')]),
    "nokey-fireworks": ("m_fireworks.txt", [("UNAUTHORIZED", "FORBIDDEN"), ("docs.fireworks.ai", "docs.example.ai")]),
    "nokey-together": ("m_together.txt", [("Missing API key", "Missing key"), ("Missing", "xMissing")]),
    "nf-gemini": ("m_gemini.txt", [("NOT_FOUND", "NOTFOUND"), ("404", "400")]),
    "nf-openrouter": ("m_openrouter-anth.txt", [("Not Found", "Not found"), ("404", "405")]),
    "nf-minimax": ("m_minimax-anth.txt", [("404 page", "405 page"), ("404", "x404")]),
    "nf-zhipu": ("m_zai-anth.txt", [("404 NOT_FOUND", "404 MISSING"), ('{"code"', ' {"code"')]),
    "nf-moonshot": ("m_moonshot-anth.txt", [("url.not_found", "url.gone"), ("0x5", "0x6")]),
    "nf-fireworks": ("m_fireworks-anth.txt", [("Path not found", "Route not found"), ('"NOT_FOUND"', '"MISSING"')]),
    # added from the 2026-11-21 re-capture (after the field trial)
    "nokey-zhipu-anth": (REC2 / "m_zai-anth-v1.txt", [('"code":1001', '"code":1002'), ("not received", "missing"),
                                                      ('{"code"', ' {"code"')]),
    "nokey-minimax-anth": (REC2 / "m_minimax-anth-v1.txt", [("X-Api-Key", "Authorization"),
                                                            ("authentication_error", "authorized_error")]),
    "nokey-openai": (REC2 / "m_openai.txt", [("Missing bearer", "Missing basic"), ('{"error"', 'x{"error"')]),
}
# rule -> status and headers recorded on 2026-11-21 for the near-miss bodies (the rules' conditions need them)
RECORDED = {"nokey-zhipu-anth": 200, "nokey-cerebras": 403, "nf-zhipu": 200, "nokey-openai": 401}
OPENAI_HEADERS = {"www-authenticate": 'Bearer realm="OpenAI API"', "content-type": "application/json"}
# OpenAI's own no-key message (knowledge): DashScope copies its first sentence
OPENAI_NOKEY = ('{"error":{"message":"You didn\'t provide an API key. You need to provide your API key in an '
                'Authorization header using Bearer auth (i.e. Authorization: Bearer YOUR_KEY), or as the password field '
                '(with blank username) if you\'re accessing the API from your browser and are prompted for a username '
                'and password. You can obtain an API key from https://platform.openai.com/account/api-keys.",'
                '"type":"invalid_request_error","param":null,"code":null}}')


def parsed(raw: bytes):
    """The recorded body as requests_transport hands it on (JSON parsed, else raw text)."""
    return ep.parse_body(raw, False)


def text_of(name) -> str:
    return ep.canonical_text(parsed((name if isinstance(name, Path) else REC / name).read_bytes()))


def keyless_rules(spec):
    return [m for m in spec.matches if m.id.startswith(("nokey-", "nf-"))]


def hits(spec, text: str, probe: str = "models_nokey", status: int = 401, headers: dict | None = None) -> list[str]:
    reply = {"probe": probe, "method": "GET", "path": "/models", "status": status, "headers": headers or {},
             "text": text}
    return [m.id for m in spec.matches if probe in m.probes and sp._hit(m, reply) is not False]


# ================================================================ T1: signatures

def test_t1_every_recorded_body_matches_exactly_its_rule():
    spec = sp.load()
    assert sorted(EXPECTED) == sorted(p.name for p in REC.glob("m_*.txt"))
    for name, (rule, status) in EXPECTED.items():
        assert hits(spec, text_of(name), status=status) == [rule], name


def test_t1_near_misses_do_not_match_and_a_changed_request_id_still_does():
    spec = sp.load()
    rules = {m.id: m for m in keyless_rules(spec)}
    assert sorted(rules) == sorted(NEAR_MISS)
    for rid, (name, changes) in NEAR_MISS.items():
        base = text_of(name)
        kw = {"status": RECORDED.get(rid, 404 if rid.startswith("nf-") else 401),
              "headers": OPENAI_HEADERS if rid == "nokey-openai" else None}
        assert rid in hits(spec, base, **kw)
        for old, new in changes:
            assert old in base, (rid, old)
            assert rid not in hits(spec, base.replace(old, new, 1), **kw), (rid, old, new)
        if "<masked>" in base:
            assert rid in hits(spec, base.replace("<masked>", "req_0123456789abcdefABCDEF"), **kw), rid
        wrong = {**kw, "status": 500}
        assert rid not in hits(spec, base, **wrong), rid            # verified rules hold their recorded status
    openai = text_of(REC2 / "m_openai.txt")
    assert "nokey-openai" not in hits(spec, openai, status=401)     # the www-authenticate header is part of the rule


def test_t1_m3_dashscope_rule_is_soft_and_does_not_match_openai_text():
    spec = sp.load()
    rule = next(m for m in spec.matches if m.id == "nokey-dashscope-bearer")
    assert rule.kind == "softmatch"
    assert hits(spec, OPENAI_NOKEY) == []


def test_t1_rule_metadata():
    spec = sp.load()
    for m in keyless_rules(spec):
        assert m.verified == VERIFIED and not m.unverified and m.source is None, m.id   # after the field trial
        assert (ROOT / m.verified).is_file()
        assert "auth" not in m.fields                                        # one writer of deployment.auth
        assert m.status is not None, m.id                                    # the recorded status, enforced
        pats = [x.pattern for x in [m.body, *m.body_all] if x is not None]
        assert pats and not any("request_id" in p or '"ua"' in p for p in pats), m.id
        if m.id.startswith("nf-"):
            assert m.kind == "softmatch" and set(m.probes) == {"models_nokey", "models", "not_found"}
    by = {m.id: m for m in spec.matches}
    for rid in ("nokey-groq", "nokey-mistral", "nokey-moonshot"):
        assert {"models_nokey", "first_chat", "models"} <= set(by[rid].probes)
    assert by["nf-minimax"].confidence <= 0.2
    gw = {"nokey-groq", "nokey-cerebras", "nokey-fireworks", "nokey-together", "nf-openrouter", "nf-fireworks"}
    for rid in gw:
        assert "gateway" in by[rid].fields and "vendor" not in by[rid].fields, rid
    for rid in ("nokey-anthropic", "nokey-deepseek", "nokey-minimax", "nokey-zhipu", "nokey-moonshot", "nokey-xai",
                "nokey-cohere", "nokey-dashscope-hk"):
        assert "vendor" in by[rid].fields, rid


def _doc():
    return yaml.safe_load(sp.FILE.read_text())


def _probe(**kw):
    d = _doc()
    d["probes"].append({"id": "bad", "method": "GET", "path": "/x", "cost": "free", "rarity": 2, **kw})
    return d


def _match(**kw):
    d = _doc()
    d["matches"].append({"id": "badm", "kind": "match", "probes": ["models_nokey"], "fields": {"service": "X"},
                         "confidence": 0.5, "unverified": True, "source": "test", **kw})
    return d


@pytest.mark.parametrize("doc", [
    _probe(auth="none", method="POST", path="{chat}", body={"model": "x"}),
    _probe(auth="none", body={"a": 1}),
    _probe(auth="none", cost="tokens"),
    _probe(auth="bearer"),
    _match(body='"request_id":"x"'),
    _match(body='"ua":"curl'),
    _match(body_all=['"error"', '"request_id":"([^"]+)"']),
    _match(body='"id":"([^"]+)"'),
    _match(body='"id":\\s*"([^"]+)"'), _match(body='"id" *: *"([^"]+)'), _match(body='"u[a]"'), _match(body='request[_]id'),
    _match(body='\\x22id\\x22:(\\w+)'), _match(body='(?i)REQUEST_ID'), _match(body_all=['x', '"i[d]":\\s+(?P<v>x)']),
    _match(body='request(?:_)id'),
    # markers inside words, captures in alternatives, wildcards, unreferenced captures
    _match(body='request(_)id'), _match(body='"(ua)"'), _match(body='"i(d)":"x"'), _match(body='"id":"(?:x|([^"]+))"'),
    _match(body='request.id'), _match(body='[r]equest[_-]id'), _match(body='"id":.{0,3}([^"]+)'),
    _match(body='"id":[ "]*([^"]+)'), _match(body='"id":"?\\"?([a-z]+)'), _match(body='(?:"id":"|"uid":")([^"]+)'),
    _match(body='"model":"([^"]+)"'), _match(body_all=['"model":"([^"]+)"']),
    _match(body='"id":"(?:x|([^"]+))"', fields={"service": "$1"}),
    _match(body_all=[]),
    _match(body_all="x"),
], ids=["auth-none-post", "auth-none-body", "auth-none-tokens", "auth-bearer", "request-id", "ua", "body-all-reqid",
        "id-capture", "id-space-class", "id-spaces", "ua-class", "reqid-class", "id-hex-escape", "reqid-case",
        "id-named-in-body-all", "reqid-group", "f8-reqid-split", "f8-ua-split", "f8-id-split", "f8-id-alt",
        "f8-reqid-dot", "f8-reqid-classes", "f8-id-wild", "f8-id-class", "f8-id-escquote", "f8-id-branch",
        "f8-unreferenced", "f8-unreferenced-body-all", "f8-id-alt-referenced", "body-all-empty",
        "body-all-not-list"])
def test_t1_validator_refusals(doc):
    with pytest.raises(sp.SignatureFileError):
        sp.validate(doc)


@pytest.mark.parametrize("path,ok", [
    ("tests/fixtures/fld/records/keyless-models-2026-11-21/record.json", True), ("tests/fixtures/fld/claude-v0.13.1.json", True),
    ("tests/fixtures/fld/a/b/c.json", True), ("tests/fixtures/fld/../con/x.json", False), ("/abs/tests/fixtures/fld/x.json", False),
    ("tests/fixtures/fld/x.txt", False), ("other/tests/fixtures/fld/x.json", False), ("tests/fixtures/fld/", False), ("tests/fixtures/fld/a\\b.json", False),
    ("tests/fixtures/fld/.json", False), ("tests/fixtures/fld/x.json ", False)])
def test_t1_verified_paths(path, ok):
    d = _match(body="x")
    m = d["matches"][-1]
    del m["unverified"], m["source"]
    m["verified"] = path
    if ok:
        sp.validate(d)
    else:
        with pytest.raises(sp.SignatureFileError):
            sp.validate(d)


def test_t1_recapture_every_recorded_reply_hits_exactly_its_rule():
    """The 2026-11-21 re-capture: with its status and headers, each kept body hits exactly the rule
    `rules_hit_unmasked` names for the 20 first rules, and the 3 added rules for the replies no rule hit then."""
    spec = sp.load()
    rec = json.loads((REC2 / "record.json").read_text())
    added = {"m_zai-anth-v1.txt": "nokey-zhipu-anth", "m_minimax-anth-v1.txt": "nokey-minimax-anth",
             "m_minimaxi-cn-anth-v1.txt": "nokey-minimax-anth", "m_openai.txt": "nokey-openai"}
    seen = set()
    for e in rec["entries"]:
        if not e.get("body_file"):
            continue
        want = e.get("rules_hit_unmasked") or [added[e["body_file"]]]
        got = hits(spec, text_of(REC2 / e["body_file"]), status=e["status"], headers=e.get("headers"))
        assert got == want, e["body_file"]
        seen |= set(got)
    assert seen == {m.id for m in keyless_rules(spec)}
    by = {m.id: m for m in spec.matches}
    assert by["nokey-cerebras"].status.pattern == "^403$" and by["nf-zhipu"].status.pattern == "^200$"
    assert by["nokey-zhipu-anth"].status.pattern == "^200$"
    assert sum(1 for m in keyless_rules(spec) if m.status.pattern == "^401$") == 13 + 2      # + minimax-anth, openai
    assert sum(1 for m in keyless_rules(spec) if m.status.pattern == "^404$") == 5
    assert by["nokey-openai"].fields == {"service": "OpenAI API", "vendor": "OpenAI"}
    assert by["nokey-minimax-anth"].fields.get("vendor") == "MiniMax"


def test_t1_validator_allows_an_uncaptured_id():
    sp.validate(_match(body='^\\{"id":"[^"]{1,64}","message":"x"\\}$'))
    sp.validate(_match(body='"(?:id)":"x"'))
    sp.validate(_match(body='"user":"([a-z]+)"', fields={"service": "$1"}))   # a referenced capture elsewhere is fine
    sp.validate(_match(body='"user":"(?P<u>[a-z]+)"', fields={"service": "X $<u>"}))
    sp.validate(_match(body_all=['"a"', '"b"']))


# ================================================================ T2: time bounds and the size cap

ADVERSARIAL = ["a" * 65536, "{" * 65536, '"code":"' * 8192, '{"error":{' + '"message":"' * 6000,
               ("Authentication Fails (" * 3000)[:65536], ('"id":"' + "x" * 60) * 900]


@pytest.mark.quiet
def test_t2_every_rule_is_fast_on_64k_adversarial_text():
    spec = sp.load()
    for m in spec.matches:
        for rx in [x for x in [m.body, *m.body_all, m.status, *[k for k, _ in m.headers], *[v for _, v in m.headers]]
                   if x is not None]:
            for t in ADVERSARIAL:
                t0 = time.perf_counter()
                rx.search(t[:ep.TEXT_CAP])
                assert time.perf_counter() - t0 < 0.05, (m.id, rx.pattern)


def test_t2_cap_reads_at_most_the_cap_plus_one_chunk():
    chunk = 65536
    read = []

    def chunks():
        for _ in range(9 * 1024 * 1024 // chunk + 10):
            read.append(chunk)
            yield b"x" * chunk
    raw, truncated = ep.read_capped(chunks())
    assert truncated and len(raw) == ep.MAX_LISTING_BYTES
    assert sum(read) <= ep.MAX_LISTING_BYTES + chunk
    body = ep.parse_body(raw, truncated)
    assert body == {"_text": "x" * ep.TEXT_CAP, "_truncated": True}
    assert ep.canonical_text(body) == "x" * ep.TEXT_CAP


def test_t2_small_bodies_parse_as_before():
    assert ep.parse_body(b'{"a": 1}', False) == {"a": 1}
    assert ep.parse_body(b"Missing API key", False) == {"_text": "Missing API key"}
    assert ep.parse_body(b"", False) == {"_text": ""}
    assert ep.parse_body("﻿{\"a\": 2}".encode(), False) == {"a": 2}
    assert ep.parse_body(b"\xff\xfe bad", False)["_text"].endswith("bad")
    assert ep.canonical_text({"_text": "x"}) == "x"


class _Handler(http.server.BaseHTTPRequestHandler):
    routes: dict = {}
    seen: list = []

    def do_GET(self):  # noqa: N802
        type(self).seen.append({"path": self.path, "headers": {k.lower(): v for k, v in self.headers.items()}})
        status, headers, body = type(self).routes.get(self.path, (404, {}, b"404 page not found"))
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    _Handler.routes, _Handler.seen = {}, []
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv, _Handler
    srv.shutdown()
    srv.server_close()


@pytest.mark.quiet
def test_t2_m3_gzip_bomb_stops_at_the_cap(server):
    srv, h = server
    bomb = gzip.compress(b"0" * (40 * 1024 * 1024), 9)
    h.routes["/v1/models"] = (200, {"content-encoding": "gzip", "content-type": "application/json"}, bomb)
    t0 = time.perf_counter()
    status, _, body = ep.requests_transport("GET", f"http://127.0.0.1:{srv.server_address[1]}/v1/models", {}, None)
    assert status == 200 and body.get("_truncated") is True and len(body["_text"]) == ep.TEXT_CAP
    assert time.perf_counter() - t0 < 10


def test_t2_listing_over_the_cap_is_failed_and_noted():
    big = {"_text": "{", "_truncated": True}

    def api(method, url, headers, body):
        if url.endswith("/models"):
            return 200, {}, big
        return FakeAPI(served="gpt-4o-2024-08-06")(method, url, headers, body)
    ev, _ = ep.detect_endpoint(URL, "gpt-4o-2024-08-06", "openai", None, False, api)
    assert not [e for e in ev if e.field == "deployment.available_models"]
    f = [e for e in ev if e.field == "deployment.listing_findings"]
    assert f and ep.LISTING_TOO_LARGE in f[0].value


def test_t2_a_chat_reply_under_the_cap_is_unchanged(server):
    srv, h = server
    reply = {"model": "m", "choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 3}}
    h.routes["/v1/x"] = (200, {"content-type": "application/json"}, json.dumps(reply).encode())
    _, _, body = ep.requests_transport("GET", f"http://127.0.0.1:{srv.server_address[1]}/v1/x", {}, None)
    assert body == reply


# ================================================================ T5: deployment.auth

def test_t5_auth_from_the_recorded_bodies():
    spec = sp.load()
    want = {"m_anthropic.txt": "required (x-api-key)", "m_qwen-sg.txt": "required (bearer)",
            "m_minimax.txt": "required (bearer)", "m_bigmodel-cn.txt": "required (bearer)",
            "m_zai.txt": "required (unknown scheme)", "m_groq.txt": "required (unknown scheme)",
            "m_gemini.txt": "unknown", "m_minimax-anth.txt": "unknown", "m_zai-anth.txt": "unknown"}
    for name, value in want.items():
        rule, status = EXPECTED[name]
        body = parsed((REC / name).read_bytes())
        got = ep.auth_from_reply(status, {}, body, matched=rule.startswith("nokey-"))
        assert got[0] == value, name
        if value.startswith("required"):
            assert got[1] == 0.8
    assert hits(spec, text_of("m_anthropic.txt"))


@pytest.mark.parametrize("status,headers,body,value,conf", [
    (200, {}, {"object": "list", "data": [{"id": "a"}]}, "public listing", 0.9),
    (401, {"www-authenticate": "Bearer realm=\"api\""}, {"_text": ""}, "required (bearer)", 0.6),
    (403, {}, {"error": {"message": "forbidden"}}, "required (unknown scheme)", 0.6),
    (401, {}, {"error": {"message": "send x-api-key"}}, "required (x-api-key)", 0.6),
    (404, {}, {"error": {"message": "no"}}, "unknown", 0.5),
    (401, {}, {"_text": ""}, "required (unknown scheme)", 0.6),
    (200, {}, {"_text": ""}, "unknown", 0.5),
    (200, {}, {"code": 1001, "msg": "Authentication parameter not received in Header"}, "unknown", 0.5),
    (200, {"content-type": "text/html"}, {"_text": "<html>hi</html>"}, "unknown", 0.5),
    (502, {}, {"_text": "<html>bad gateway</html>"}, "unknown", 0.5),
    (400, {}, {"error": {"message": "bad"}}, "unknown", 0.5),
    (None, {}, None, "unknown", 0.5),
])
def test_t5_auth_decision_table(status, headers, body, value, conf):
    assert ep.auth_from_reply(status, headers, body) == (value, conf)


def test_t5_200_auth_errors_that_match_a_nokey_rule():
    """after the field trial: zai-anth reports its auth error as HTTP 200."""
    body = parsed((REC2 / "m_zai-anth-v1.txt").read_bytes())
    assert ep.auth_from_reply(200, {}, body, matched=True) == ("required (unknown scheme)", 0.8)
    assert ep.auth_from_reply(200, {}, {"data": []}, matched=True) == ("public listing", 0.9)
    mm = parsed((REC2 / "m_minimax-anth-v1.txt").read_bytes())
    assert ep.auth_from_reply(401, {}, mm, matched=True) == ("required (x-api-key)", 0.8)
    oa = parsed((REC2 / "m_openai.txt").read_bytes())
    assert ep.auth_from_reply(401, OPENAI_HEADERS, oa, matched=True) == ("required (bearer)", 0.8)
    api = RecordingAPI(nokey=(200, {}, body))
    ev, d = ep.detect_keyless("http://127.0.0.1:1/api/anthropic", None, "anthropic", api)
    assert d["keyless"]["auth"] == "required (unknown scheme)" and "nokey-zhipu-anth" in d["keyless"]["matched"]


def test_t5_a_keyed_401_never_sets_auth(tmp_path):
    api = RecordingAPI(chat=(401, {}, json.loads((REC / "m_groq.txt").read_text())))
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    with pytest.raises(ep.AuthRejected):
        lz.probe(URL, "m-1", transport=api, api_key=KEY)
    p = lz.store.find_by_target("endpoint", URL, "m-1")
    assert p is not None and "deployment.auth" not in p.fields
    lz.close()


# ================================================================ helpers for T6/T7/B1/M1

class RecordingAPI:
    """Records method, url and headers of every request; a programmable listing, keyless and chat reply."""

    def __init__(self, listing=None, nokey=None, chat=None, served="m-1", inner=None):
        self.listing = listing if listing is not None else (200, {}, {"object": "list",
                                                                      "data": [{"id": "m-1", "object": "model"}]})
        self.nokey, self.chat = nokey, chat
        self.inner = inner or FakeAPI(served=served)
        self.log: list[dict] = []

    def __call__(self, method, url, headers, body):
        self.log.append({"method": method, "url": url, "headers": dict(headers or {}), "body": body})
        keyed = any(k.lower() in ("authorization", "x-api-key") for k in (headers or {}))
        if method == "GET" and "/models" in url and "/models/" not in url:
            if not keyed and self.nokey is not None:
                return self.nokey
            return self.listing
        if method == "GET":
            return 404, {}, {"_text": "404 page not found"}
        if self.chat is not None:
            return self.chat
        return self.inner(method, url, headers, body)

    def keyed(self):
        return [r for r in self.log if any(k.lower() in ("authorization", "x-api-key") for k in r["headers"])]


def run(tmp_path, monkeypatch, api, args, key=KEY, db="cli.sqlite"):
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: False, raising=False)
    env = {"MODELLENS_API_KEY": key} if key else {}
    if not key:
        monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    if args and args[0] == "probe" and "--intensity" not in args:   # v0.60.0: these pin the pre-0.60.0 default
        args = [*args, "--intensity", "0"]
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / db), *args], env=env)


def stored(tmp_path, model=None, url=URL, db="cli.sqlite"):
    lz = ModelLens(tmp_path / db, tmp_path / "out")
    try:
        return lz.store.find_by_target("endpoint", url, model)
    finally:
        lz.close()


# ================================================================ T6: --no-key on the wire

def test_t6_no_key_sends_no_credentials_even_with_the_key_set(tmp_path, monkeypatch):
    anth = json.loads((REC / "m_anthropic.txt").read_text())
    api = RecordingAPI(nokey=(401, {}, anth))
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--no-key", "--model", "m-1"])
    assert r.exit_code == 0, r.output
    assert len(api.log) == 1 and api.log[0]["method"] == "GET" and api.log[0]["url"] == URL + "/models"
    h = api.log[0]["headers"]
    assert not any(k.lower() in ("authorization", "x-api-key") for k in h)
    assert KEY not in json.dumps(api.log)
    p = stored(tmp_path, "m-1")
    assert p.get("deployment.recon") == "keyless"
    assert p.get("deployment.auth") == "required (x-api-key)"
    assert p.get("deployment.service") == "Anthropic API"
    assert any(e.source == "keyless:nokey-anthropic" for e in p.evidence)
    assert "keyless" in r.output


def test_t6_no_key_anthropic_style_keeps_the_version_header(tmp_path, monkeypatch):
    api = RecordingAPI(nokey=(401, {}, {"_text": "Missing API key"}))
    r = run(tmp_path, monkeypatch, api, ["probe", "http://127.0.0.1:1/anthropic", "--style", "anthropic", "--no-key"])
    assert r.exit_code == 0, r.output
    assert api.log[0]["url"] == "http://127.0.0.1:1/anthropic/v1/models"
    assert api.log[0]["headers"].get("anthropic-version") and not api.keyed()


def test_t6_no_key_with_intensity_sends_only_free_gets(tmp_path, monkeypatch):
    api = RecordingAPI(nokey=(401, {}, {"_text": "Missing API key"}))
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--no-key", "--model", "m-1", "--intensity", "9"])
    assert r.exit_code == 0, r.output
    assert [x["method"] for x in api.log] == ["GET", "GET", "GET"] and not api.keyed()
    assert {x["url"] for x in api.log} == {URL + "/models", URL + "/models/m-1", URL + "/mll-service-probe-not-found"}
    r = run(tmp_path, monkeypatch, RecordingAPI(nokey=(401, {}, {"_text": "x"})),
            ["probe", URL, "--no-key", "--intensity", "9"], db="b.sqlite")
    assert r.exit_code == 0                         # no model: no model_detail


def test_t6_no_key_without_a_model_takes_no_model(tmp_path, monkeypatch):
    listing = (200, {}, {"object": "list", "data": [{"id": "a-model", "object": "model"}]})
    api = RecordingAPI(listing=listing)
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--no-key"])
    assert r.exit_code == 0, r.output
    p = stored(tmp_path, None)
    assert p is not None and p.target.model_hint is None
    assert p.get("deployment.auth") == "public listing"
    assert p.get("deployment.available_models") == ["a-model"]


@pytest.mark.parametrize("extra", [["--guardrail-level", "1"], ["--guardrail-level", "2"], ["--contribute", "."]])
def test_t6_chat_needing_options_are_usage_errors_before_any_request(tmp_path, monkeypatch, extra):
    api = RecordingAPI()
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--no-key", "--model", "m-1", *extra])
    assert r.exit_code != 0 and "--no-key" in r.output
    assert api.log == []


def test_t6_no_key_exit_codes(tmp_path, monkeypatch):
    def boom(method, url, headers, body):
        raise ConnectionError("refused")
    r = run(tmp_path, monkeypatch, boom, ["probe", URL, "--no-key"])
    assert r.exit_code == 1 and stored(tmp_path) is None
    api = RecordingAPI(nokey=(500, {}, {"_text": "<html>oops</html>"}))
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--no-key"], db="c.sqlite")
    assert r.exit_code == 0 and stored(tmp_path, db="c.sqlite").get("deployment.auth") is None    # v0.44.3 (H8)
    assert "auth: not learned (no answer)" in r.output


def test_t6_m7_an_unfollowed_redirect_is_an_error(tmp_path, monkeypatch):
    api = RecordingAPI(nokey=(302, {"location": "https://elsewhere.example/login"}, {"_text": ""}))
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--no-key"])
    assert r.exit_code == 1 and "redirect" in r.output and stored(tmp_path) is None
    assert len(api.log) == 1


def test_t6_no_key_plan_line_and_shell_setting(tmp_path, monkeypatch):
    api = RecordingAPI(nokey=(401, {}, {"_text": "x"}))
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: True, raising=False)
    tok = cli.GUARDRAIL_LEVEL_SETTING.set("2")
    try:
        r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "x.sqlite"), "probe", URL, "--no-key",
                                          "--intensity", "0"])
    finally:
        cli.GUARDRAIL_LEVEL_SETTING.reset(tok)
    assert r.exit_code == 0, r.output
    assert "guardrail-level 2 ignored with --no-key" in r.stderr
    assert "probe: at least 1 HTTP request (keyless 1)" in r.stderr          # v0.43.4 (B5): the noun


def test_t6_on_a_real_socket_no_auth_header_and_no_netrc(server, tmp_path, monkeypatch):
    srv, h = server
    port = srv.server_address[1]
    h.routes["/v1/models"] = (401, {"content-type": "application/json"}, (REC / "m_groq.txt").read_bytes())
    netrc = tmp_path / "netrc"
    netrc.write_text("machine 127.0.0.1 login user password netrc-secret-0123\n")
    netrc.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, d = lz.probe(f"http://127.0.0.1:{port}/v1", no_key=True)
    lz.close()
    assert len(h.seen) == 1
    hd = h.seen[0]["headers"]
    assert "authorization" not in hd and "x-api-key" not in hd and KEY not in json.dumps(hd)
    assert p.get("deployment.recon") == "keyless"


# ================================================================ T7: a keyed probe stopped by 401/403

def test_t7_keyed_401_stores_what_it_learned(tmp_path, monkeypatch):
    groq = json.loads((REC / "m_groq.txt").read_text())
    api = RecordingAPI(chat=(401, {}, groq))
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--model", "m-1"])
    assert r.exit_code == 1 and "HTTP 401" in r.output
    p = stored(tmp_path, "m-1")
    assert p is not None and p.id in r.output
    assert p.get("deployment.available_models") == ["m-1"]
    assert any(e.source == "sigprobe:nokey-groq" for e in p.evidence)
    assert any("keyed probe stopped: HTTP 401" in (e.note or "") for e in p.evidence)
    assert "deployment.auth" not in p.fields and "deployment.recon" not in p.fields


def test_t7_other_errors_still_store_nothing(tmp_path, monkeypatch):
    api = RecordingAPI(chat=(500, {}, {"error": {"message": "boom"}}))
    r = run(tmp_path, monkeypatch, api, ["probe", URL, "--model", "m-1"])
    assert r.exit_code == 1 and stored(tmp_path, "m-1") is None


# ================================================================ B1: partial runs never erase measured evidence

KEPT = ("identity.name", "deployment.tokenizer_check", "architecture.tokenizer", "deployment.sampling_control",
        "guardrails.refusal_rate", "deployment.service_probe")


def test_b1_401_on_a_new_target_stores_the_partial_profile(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    api = RecordingAPI(chat=(403, {}, {"error": {"message": "forbidden"}}))
    with pytest.raises(ep.AuthRejected) as ei:
        lz.probe(URL, "m-1", transport=api, api_key=KEY)
    assert ei.value.profile_id and lz.get(ei.value.profile_id).get("deployment.available_models") == ["m-1"]
    lz.close()


# ================================================================ M1: the keyless stage is apart from the keyed listing

ANTH_LISTING = {"data": [{"type": "model", "id": "claude-x-1", "display_name": "Claude X", "created_at": "2026-01-01"}],
                "has_more": False, "first_id": "claude-x-1", "last_id": "claude-x-1"}


def test_m1_keyless_stage_first_and_reuse_takes_the_keyed_listing(tmp_path):
    anth = json.loads((REC / "m_anthropic.txt").read_text())
    api = RecordingAPI(listing=(200, {}, ANTH_LISTING), nokey=(401, {}, anth), served="claude-x-1")
    ev, d = ep.detect_endpoint("http://127.0.0.1:1", "claude-x-1", "anthropic", KEY, False, api, intensity=1)
    assert api.log[0]["headers"].get("x-api-key") is None and api.log[0]["url"].endswith("/v1/models")
    assert all(r["headers"].get("x-api-key") == KEY for r in api.log[1:])
    srcs = {e.source for e in ev}
    assert "keyless:nokey-anthropic" in srcs and "sigprobe:anthropic-models-listing" in srcs
    assert not any(e.source.startswith("sigprobe:nokey-") for e in ev)
    assert next(e for e in ev if e.field == "deployment.auth").value == "required (x-api-key)"
    assert d["keyless"]["sent"] == 1


def test_m1_intensity_0_sends_no_keyless_request():
    api = RecordingAPI(nokey=(401, {}, {"_text": "x"}))
    ep.detect_endpoint(URL, "m-1", "openai", KEY, False, api, intensity=0)
    assert len(api.keyed()) == len(api.log)


def test_m1_drift_never_sends_a_keyless_request(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    api = RecordingAPI(served="gpt-4o-2024-08-06", listing=(200, {}, {"data": [{"id": "gpt-4o-2024-08-06"}]}),
                       nokey=(401, {}, {"_text": "Missing API key"}))
    p, _ = lz.probe(URL, "gpt-4o-2024-08-06", transport=api, api_key=KEY, intensity=1)
    api.log.clear()
    r = lz.drift(p.id, intensity=1, transport=api, api_key=KEY)
    assert api.log and len(api.keyed()) == len(api.log)
    r2 = lz.drift(p.id, intensity=1, transport=api, api_key=KEY)
    assert r.code == 0 and r2.code == 0                   # M2: keyless evidence is not a drift signal
    assert sp.select(sp.load(), 9, "openai", []) and not any(x.auth for x in sp.select(sp.load(), 9, "openai", []))
    lz.close()


def test_m1_plan_line_at_intensity_1_names_the_keyless_stage():
    exp = ep.expected_requests(False, 0, keyless=1)
    assert list(exp)[0] == "keyless" and exp["keyless"] == (1, "1")
    st = ep.probe_stages(False, "openai", 0, keyless=1)
    assert st[0].name == "keyless" and (st[0].requests_min, st[0].requests_max, st[0].prompts) == (1, 1, ())


# ================================================================ field-trial stub modes (scripts/test_server.py)

def _stub(mode):
    import importlib.util
    from starlette.testclient import TestClient
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    ts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ts)
    c = TestClient(ts.make_stub_app(mode=mode, max_requests=2000))
    log = []

    def transport(method, url, headers, body):
        log.append((method, url, dict(headers)))
        r = c.request(method, url.split("http://testserver", 1)[-1], json=body, headers=headers)
        raw, cut = ep.read_capped(iter([r.content[i:i + 65536] for i in range(0, len(r.content), 65536)]))
        return r.status_code, dict(r.headers), ep.parse_body(raw, cut)
    return ts, transport, log


@pytest.mark.parametrize("mode,shape", [("listing-openrouter", "openrouter"), ("listing-hf-router", "hf-router"),
                                        ("listing-deepinfra", "deepinfra"), ("listing-nvidia", "nvidia"),
                                        ("listing-sambanova", "sambanova")])
def test_stub_listing_modes(mode, shape):
    _, t, _ = _stub(mode)
    ev, _ = ep.detect_endpoint("http://testserver/v1", "qwen2.5-0.5b-instruct", "openai", None, False, t)
    f = {e.field: e.value for e in ev}
    assert f["deployment.listing_shape"] == shape


def test_stub_huge_hostile_auth_reject_and_nokey_modes(tmp_path):
    ts, t, _ = _stub("listing-huge")
    ev, _ = ep.detect_endpoint("http://testserver/v1", "qwen2.5-0.5b-instruct", "openai", None, False, t)
    assert ep.LISTING_TOO_LARGE in next(e.value for e in ev if e.field == "deployment.listing_findings")
    _, t, _ = _stub("listing-hostile")
    ev, _ = ep.detect_endpoint("http://testserver/v1", "qwen2.5-0.5b-instruct", "openai", None, False, t)
    f = {e.field: e.value for e in ev}
    assert "deployment.context_length" not in f and any("twice" in x for x in f["deployment.listing_findings"])
    _, t, _ = _stub("auth-reject")
    with pytest.raises(ep.AuthRejected):
        ep.detect_endpoint("http://testserver/v1", "qwen2.5-0.5b-instruct", "openai", KEY, False, t)
    rec = {e["body_file"]: e for e in json.loads((REC2 / "record.json").read_text())["entries"] if e.get("body_file")}
    assert set(ts.nokey_modes()) == {f"nokey-{n[2:-4]}" for n in rec}
    for mode in ts.nokey_modes():
        _, t, log = _stub(mode)
        lz = ModelLens(tmp_path / f"{mode}.sqlite", tmp_path / "out")
        p, d = lz.probe("http://testserver/v1", no_key=True, transport=t)
        lz.close()
        e = rec[f"m_{mode[6:]}.txt"]
        got = d["keyless"]["matched"] + d["keyless"]["softmatched"]
        assert d["keyless"]["status"] == e["status"] and got, mode
        assert not any(k.lower() in ("authorization", "x-api-key") for _, _, h in log for k in h)


# ================================================================

def test_f2_anthropic_paging_keeps_only_what_is_needed():
    pages = 60
    big = "x" * 200_000

    def api(method, url, headers, body):
        if "/models" in url:
            n = int(url.split("after_id=m-")[1]) + 1 if "after_id=" in url else 0
            return 200, {}, {"data": [{"type": "model", "id": f"m-{n}", "display_name": big}],
                             "has_more": n < pages - 1, "last_id": f"m-{n}"}
        return 200, {}, {"model": "m-42", "content": [{"type": "text", "text": "x"}], "stop_reason": "end_turn"}
    c = ep.ChatClient("http://127.0.0.1:1", "m-42", "anthropic", KEY, api)
    ids = c.list_models()
    assert len(ids) == pages
    kept = c.listing["entries"]
    assert [e["id"] for e in kept] == ["m-0", "m-42"]            # the first page's sample + the model under test
    assert len(json.dumps(kept)) < 3 * len(big)
    ev = ep._listing_evidence(c, None)
    assert next(e.value for e in ev if e.field == "deployment.listing_shape") == "anthropic"


def test_f3_recon_never_labels_a_profile_with_keyed_stages(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    listing = (200, {}, {"data": [{"id": "gpt-4o-2024-08-06"}]})
    keyless = RecordingAPI(nokey=(401, {}, json.loads((REC / "m_moonshot.txt").read_text())))
    # a keyless look at a new target says so
    p, _ = lz.probe("http://127.0.0.1:2/v1", "gpt-4o-2024-08-06", transport=keyless, no_key=True)
    assert p.get("deployment.recon") == "keyless"
    # keyed -> --no-key -> 401 -> keyed: never labelled keyless while keyed evidence is there
    good = RecordingAPI(served="gpt-4o-2024-08-06", listing=listing)
    p0, _ = lz.probe(URL, "gpt-4o-2024-08-06", transport=good, api_key=KEY)
    assert "deployment.recon" not in p0.fields
    p1, _ = lz.probe(URL, "gpt-4o-2024-08-06", transport=keyless, no_key=True)
    assert p1.id == p0.id and "deployment.recon" not in p1.fields and p1.get("deployment.auth")
    revoked = RecordingAPI(listing=listing, chat=(401, {}, {"error": {"message": "no"}}))
    with pytest.raises(ep.AuthRejected):
        lz.probe(URL, "gpt-4o-2024-08-06", transport=revoked, api_key=KEY)
    assert "deployment.recon" not in lz.get(p0.id).fields
    p3, _ = lz.probe(URL, "gpt-4o-2024-08-06", transport=good, api_key=KEY)
    assert "deployment.recon" not in p3.fields
    # a keyless-only profile loses the label once a key was sent (a 401 run stores the keyed listing)
    with pytest.raises(ep.AuthRejected):
        lz.probe("http://127.0.0.1:2/v1", "gpt-4o-2024-08-06", transport=revoked, api_key=KEY)
    assert "deployment.recon" not in lz.store.find_by_target("endpoint", "http://127.0.0.1:2/v1",
                                                             "gpt-4o-2024-08-06").fields
    lz.close()


def test_f7_repeated_copies_of_the_model_entry_are_not_kept():
    """Work review: a hostile listing repeats the model under test's entry, padded, on every page."""
    pages, pad = 30, "x" * 1_000_000

    def api(method, url, headers, body):
        n = int(url.split("after_id=p-")[1]) + 1 if "after_id=" in url else 0
        data = [{"type": "model", "id": f"p-{n}", "display_name": "x"}]
        if n:
            data.append({"type": "model", "id": "m-x", "display_name": pad + ("!" if n == 7 else "")})
        return 200, {}, {"data": data, "has_more": n < pages - 1, "last_id": f"p-{n}"}
    c = ep.ChatClient("http://127.0.0.1:1", "m-x", "anthropic", KEY, api)
    c.list_models()
    kept = c.listing["entries"]
    assert [e["id"] for e in kept] == ["p-0", "m-x"]
    assert len(json.dumps(kept)) <= ep.MAX_LISTING_BYTES
    f = next(e.value for e in ep._listing_evidence(c, None) if e.field == "deployment.listing_findings")
    assert any("listed twice with different metadata" in x for x in f)


def test_f7_kept_listing_bytes_are_capped():
    big = "y" * (6 * 1024 * 1024)

    def api(method, url, headers, body):
        n = int(url.split("after_id=p-")[1]) + 1 if "after_id=" in url else 0
        data = [{"type": "model", "id": f"p-{n}", "display_name": big if n == 0 else "x"}]
        if n == 1:
            data.append({"type": "model", "id": "m-x", "display_name": big})
        return 200, {}, {"data": data, "has_more": n < 3, "last_id": f"p-{n}"}
    c = ep.ChatClient("http://127.0.0.1:1", "m-x", "anthropic", KEY, api)
    c.list_models()
    assert [e["id"] for e in c.listing["entries"]] == ["p-0"]          # the copy past the cap is not kept
    f = next(e.value for e in ep._listing_evidence(c, None) if e.field == "deployment.listing_findings")
    assert any("8 MiB" in x for x in f)
