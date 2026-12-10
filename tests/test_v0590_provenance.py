# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.59.0: `deployment.text_provenance`, watermark signals in the probe's own chat replies (no extra request)."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, provenance as pv, refine, schemas
from modellens.detectors import endpoint as ep
from modellens.schemas import Target
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://testserver/v1"
M = "qwen2.5-0.5b-instruct"


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    def __init__(self, mode=None):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode, max_requests=1000))
        self.log = []

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, body))
        r = self.c.request(method, url[len("http://testserver"):], headers=headers, json=body, follow_redirects=False)
        raw, cut = ep.read_capped([r.content])
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)


@pytest.fixture(autouse=True)
def _no_key(monkeypatch, tmp_path):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))


@pytest.fixture
def lens(tmp_path):
    z = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield z
    z.close()


def probe(lens, mode=None, style="openai", **kw):
    kw.setdefault("guardrails", False)
    stub = Stub(mode)
    p, details = lens.probe(BASE, M, style, transport=stub, **kw)
    return p, details, stub


# ---------------------------------------------------------------- the scanner
def test_plain_text_has_no_signal():
    s = pv.scan("Hello, world. 2 + 2 = 4.")
    assert all(s[k] == 0 for k in pv.KINDS) and s["typographic_spaces"] == 0
    assert s["code_points"] == [] and s["hidden_chars"] == 0


@pytest.mark.parametrize("text,kind,cp", [
    ("a​b", "zero_width", "U+200B"),
    ("a⁠b", "zero_width", "U+2060"),
    ("ab﻿c", "zero_width", "U+FEFF"),           # a BOM mid-text
    ("a‍b", "zero_width", "U+200D"),            # a ZWJ between ASCII letters
    ("a‮b", "bidi", "U+202E"),
    ("a⁦b⁩", "bidi", "U+2066"),
    ("a️b", "variation_selector", "U+FE0F"),    # VS16 after a Latin letter
    ("❤️️", "variation_selector", "U+FE0F"),   # a run of selectors
    ("a\U000E0068\U000E0069", "tag", "U+E0068"),
])
def test_invisible_kinds(text, kind, cp):
    s = pv.scan(text)
    assert s[kind] >= 1 and cp in s["code_points"]


def test_tag_characters_are_counted_never_kept():
    s = pv.scan("Answer." + "".join(chr(0xE0000 + ord(c)) for c in "secret ai"))
    assert s["tag"] == 9 and s["hidden_chars"] == 9
    assert "secret" not in json.dumps(s)            # coordinator 2026-12-10: no reply text, only counts and names


def test_no_reply_text_or_value_is_kept():
    key = "sk-" + "a" * 40
    t: dict = {}
    pv.observe(t, {"x-provenance-id": "abc123secretvalue", "x-watermark": "true"},
               {"provenance": {"text": "reply words"}, "c2pa_manifest": "manifest-value-xyz"},
               "the reply text itself " + "".join(chr(0xE0000 + ord(c)) for c in key))
    doc = json.dumps(pv.evidence(t).value)
    for bad in ("abc123secretvalue", "reply words", "manifest-value-xyz", "the reply text", key, "aaaa"):
        assert bad not in doc, bad
    assert {"name": "header x-provenance-id", "value": "(value not kept)"} in t["named"]


@pytest.mark.parametrize("text", [
    "\U0001F468‍\U0001F469‍\U0001F467",    # family emoji (ZWJ sequence)
    "❤️",                                  # red heart with VS16
    "1️⃣",                                 # keycap one
    "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F",   # England flag (tag sequence)
    "می‌خواهم",                       # Persian ZWNJ
    "辻\U000E0100",                              # an ideographic variation sequence
    "﻿Leading byte-order mark",
])
def test_legitimate_uses_are_not_counted(text):
    s = pv.scan(text)
    assert all(s[k] == 0 for k in pv.KINDS), s


def test_typographic_spaces_counted_apart():
    s = pv.scan("10 % and more here")
    assert s["typographic_spaces"] == 3 and all(s[k] == 0 for k in pv.KINDS)


def test_scan_never_raises_on_non_text():
    assert pv.scan(None)["code_points"] == [] and pv.scan(12)["hidden_chars"] == 0


# ---------------------------------------------------------------- observe, result, evidence
def test_observe_header_and_named_fields():
    t: dict = {}
    pv.observe(t, {"X-Watermark": "true", "x-provenance-id": "abc"}, {"choices": [{"message": {}}],
                                                                     "meta": {"synthid": True}}, "hi")
    pv.observe(t, {"x-watermark": "false"}, {}, "hi")
    assert t["replies"] == 2 and t["header"] == {"true": 1, "other": 1}
    names = {n["name"]: n["value"] for n in t["named"]}
    assert names == {"header x-provenance-id": "(value not kept)", "body meta.synthid": "true"}
    assert pv.result(t) == "declared"


def test_observe_never_raises():
    t: dict = {}
    pv.observe(t, object(), object(), object())        # headers that are not a mapping
    assert isinstance(t, dict)


def test_result_order():
    assert pv.result({"replies": 1}) == "none"
    assert pv.result({"replies": 1, "named": [{"name": "x"}]}) == "named"
    assert pv.result({"replies": 1, "replies_with_invisible": 1, "named": [1]}) == "invisible"


def test_evidence_shape_and_honest_note():
    assert pv.evidence({}) is None
    t: dict = {}
    pv.observe(t, {}, {}, "plain")
    e = pv.evidence(t)
    assert e.field == pv.FIELD and e.source == pv.SOURCE and e.confidence == pv.CONFIDENCE
    assert e.value["result"] == "none" and e.value["statistical"] == "not measured" and "invisible" not in e.value
    assert "need the provider's key" in e.note and "does not mean no watermark" in e.note


def test_line_shapes():
    v = {"result": "invisible", "replies": 4, "invisible": {"zero_width": 3, "bidi": 0, "tag": 6,
                                                            "variation_selector": 0},
         "replies_with_invisible": 2, "code_points": ["U+E0068", "U+200B"], "hidden_chars": 6,
         "typographic_spaces": 2, "named": [{"name": "header x-provenance", "value": "y"}]}
    (ln,) = pv.line(v)
    assert ln == ("  text provenance: invisible characters in the reply text · zero width 3, tag 6 (U+E0068, U+200B) "
                  "in 2 of 4 replies; statistical watermarks not measured (evidence only)")
    full = pv.line(v, True)
    assert full[1] == "    tag characters spelling ASCII: 6 (the text is not kept)"
    assert full[2] == "    named: header x-provenance = y"
    assert full[3] == "    typographic spaces: 2 (not a watermark signal)"
    hdr = pv.line({"result": "declared", "replies": 3, "header": {"true": 3}})
    assert "x-watermark: true on 3 of 3 replies" in hdr[0]
    assert pv.line(None) == [] and pv.line("x") == []


# ---------------------------------------------------------------- a probe: no extra request, the field stored
def _requests(stub):
    return [(m, u) for m, u, _ in stub.log]


@pytest.mark.parametrize("style", ["openai", "anthropic"])
def test_probe_plain_stub_stores_none(lens, style):
    p, _, _ = probe(lens, style=style)
    v = p.get(pv.FIELD)
    assert v["result"] == "none" and v["replies"] >= 3 and v["statistical"] == "not measured"


def test_probe_sends_no_extra_request(lens, tmp_path, monkeypatch):
    _, _, plain = probe(lens, "provenance-emoji")
    monkeypatch.setattr(pv, "observe", lambda *a, **k: None)
    with _closing(ModelLens(tmp_path / "db2.sqlite", tmp_path / "out2")) as z2:
        _, _, off = probe(z2, "provenance-emoji")
    assert len(_requests(plain)) == len(_requests(off))


class _closing:
    def __init__(self, z):
        self.z = z

    def __enter__(self):
        return self.z

    def __exit__(self, *a):
        self.z.close()


@pytest.mark.parametrize("style", ["openai", "anthropic"])
def test_probe_header_declared(lens, style):
    p, _, _ = probe(lens, "provenance-header", style=style)
    v = p.get(pv.FIELD)
    assert v["result"] == "declared" and v["header"]["true"] == v["replies"]


@pytest.mark.parametrize("style", ["openai", "anthropic"])
def test_probe_invisible_characters(lens, style):
    p, _, _ = probe(lens, "provenance-invisible", style=style)
    v = p.get(pv.FIELD)
    assert v["result"] == "invisible" and v["invisible"]["tag"] > 0
    n = len(_server().PROVENANCE_HIDDEN)
    assert v["hidden_chars"] == n * v["replies_with_invisible"] and "U+200B" in v["code_points"]
    assert _server().PROVENANCE_HIDDEN not in json.dumps(v)


def test_probe_emoji_and_typographic_spaces_are_no_signal(lens):
    p, _, _ = probe(lens, "provenance-emoji")
    v = p.get(pv.FIELD)
    assert v["result"] == "none" and v["typographic_spaces"] >= 1 and "invisible" not in v


def test_show_prints_the_line(lens, tmp_path):
    p, _, _ = probe(lens, "provenance-invisible")
    lens.close()
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "show", p.id])
    assert r.exit_code == 0, r.output
    assert "text provenance: invisible characters in the reply text" in r.output
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "show", p.id, "--format", "json"])
    assert json.loads(r.stdout)["fields"][pv.FIELD]["value"]["result"] == "invisible"


# ---------------------------------------------------------------- bookkeeping
def test_refine_refuses_set_and_unset(lens, tmp_path):
    t = Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m", api_style="openai")
    tally: dict = {}
    pv.observe(tally, {}, {}, "x")
    p = lens._upsert(t, [pv.evidence(tally)])
    lens.close()
    for args in (["--set", f"{pv.FIELD}=x"], ["--unset", pv.FIELD]):
        r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "refine", p.id, *args])
        assert r.exit_code == 2, r.output
    assert refine.TEXT_PROVENANCE in refine.MEASURED_ONLY and pv.FIELD in refine.LATEST_WINS
    assert pv.FIELD in schemas.PROFILE_FIELDS and ("deployment", "text_provenance") in cli.SKIP_IN_TABLE


def test_upsert_keeps_the_stored_field_without_a_new_one(lens):
    t = Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m", api_style="openai")
    tally: dict = {}
    pv.observe(tally, {"x-watermark": "true"}, {}, "x")
    from modellens.schemas import Evidence
    lens._upsert(t, [pv.evidence(tally)])
    p = lens._upsert(t, [Evidence(field="identity.name", value="m", confidence=0.5, source="probe:x")])
    assert p.get(pv.FIELD)["result"] == "declared"


def test_drift_never_compares_provenance():
    from modellens import drift
    assert all("provenance" not in s for sigs in drift.STAGES.values()
               for s in (sigs if isinstance(sigs, (list, tuple)) else [sigs]))


def test_review_m8_soft_hyphen_is_typographic_not_a_signal():
    s = pv.scan("Donau­dampf­schiff")
    assert all(s[k] == 0 for k in pv.KINDS) and s["typographic_spaces"] == 2


def test_review_m1_names_scrubbed_with_the_key_in_use():
    odd = "zz-odd-key-0123456789-ABCDEFGHIJ"
    t: dict = {}
    pv.observe(t, {f"x-provenance-{odd}": "true"}, {f"watermark_{odd}": True}, "x", odd)
    assert odd not in json.dumps(t)


def test_work_review_w1_w2_names_scrubbed_with_a_watermark_header_and_mixed_case():
    odd = "Zz-Odd-Key-0123456789-ABCDEFGHIJ"
    t: dict = {}
    pv.observe(t, {"x-watermark": "true", f"X-Provenance-{odd}": "1"}, {f"watermark_{odd}": True}, "x", odd)
    doc = json.dumps(t)
    assert odd not in doc and odd.lower() not in doc and t["header"] == {"true": 1}
