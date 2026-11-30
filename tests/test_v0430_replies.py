# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.0 B; review M1, M2, m3: `deployment.reply_models`, what each chat reply of a probe reported."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, refine
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://testserver/v1"
M = "qwen2.5-0.5b-instruct"
KEY = "sk-test-v0430-replies-0123456789abcdef"


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    """A test_server stub mode in-process, as the real transport sees it."""

    def __init__(self, mode=None):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode, max_requests=1000))
        self.log = []

    def __call__(self, method, url, headers, body, **kw):
        assert url.startswith(BASE), url
        self.log.append((method, url, dict(headers or {}), body))
        r = self.c.request(method, url[len("http://testserver"):], headers=headers, json=body, follow_redirects=False)
        raw, cut = ep.read_capped([r.content])
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


@pytest.fixture
def lens(tmp_path):
    z = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield z
    z.close()


def probe(lens, mode=None, **kw):
    kw.setdefault("guardrails", False)
    return lens.probe(BASE, M, "openai", transport=Stub(mode), **kw)


def show(tmp_path, *args):
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


def indicators(p):
    return [x for x in (p.get(refine.INDICATORS) or []) if x["kind"] == "routing"]


# ---------------------------------------------------------------- AT4
def test_at4_replies_switch(lens, tmp_path):
    p, details = probe(lens, "replies-switch")
    v = p.get(ep.REPLY_FIELD)
    n = v["replies"]
    assert n >= 3 and set(v) == {"replies", "models"}      # community: no tokenizer stage
    assert v["models"] == [{"model": M, "provider": "StubProvA", "count": (n + 1) // 2},
                           {"model": "qwen2.5-7b-instruct", "provider": "StubProvB", "count": n // 2}]
    assert p.fields[ep.REPLY_FIELD].sources == [ep.REPLY_SOURCE]
    assert p.get("identity.name") == M                      # never filled from the replies
    ind = indicators(p)
    assert [x["text"] for x in ind] == [f"replies in one run reported 2 model ids: {M}, qwen2.5-7b-instruct"]
    out = show(tmp_path, "show", p.id).output
    line = next(ln for ln in out.splitlines() if ln.startswith("  replies:"))
    assert line == (f"  replies: 2 models across {n} replies (the API reported): {M} ×{(n + 1) // 2} (provider "
                    f"StubProvA), qwen2.5-7b-instruct ×{n // 2} (provider StubProvB)")
    assert "reply_models" not in out                        # review m3: not in the generic table
    head = out.splitlines()
    assert head.index(line) > next(i for i, ln in enumerate(head) if ln.strip() == "identity")
    for word in ("switched", "hidden", "rogue"):
        assert word not in line.lower() and all(word not in x["text"].lower() for x in ind)
    doc = json.loads(show(tmp_path, "show", p.id, "--format", "json").output)
    assert doc["fields"][ep.REPLY_FIELD]["value"] == v


def test_at4_replies_provider_alone_is_no_indicator(lens, tmp_path):
    p, _ = probe(lens, "replies-provider")
    v = p.get(ep.REPLY_FIELD)
    n = v["replies"]
    assert {(m["model"], m["provider"]) for m in v["models"]} == {(M, "StubProvA"), (M, "StubProvB")}
    assert indicators(p) == []
    line = next(ln for ln in show(tmp_path, "show", p.id).output.splitlines() if ln.startswith("  replies:"))
    assert line.startswith(f"  replies: 1 model across {n} replies (the API reported): ")


def test_at4_one_pair_line_and_refine_refused(lens, tmp_path):
    p, _ = probe(lens)
    v = p.get(ep.REPLY_FIELD)
    assert v["models"] == [{"model": M, "provider": None, "count": v["replies"]}]
    out = show(tmp_path, "show", p.id).output
    assert f"  replies: {v['replies']} × {M} (the API reported)" in out.splitlines()
    for args in (["--set", 'deployment.reply_models={"replies": 1}'], ["--unset", "deployment.reply_models"]):
        r = show(tmp_path, "refine", p.id, *args)
        assert r.exit_code == 2, r.output


def test_at4_strings_are_scrubbed_escaped_and_cut():
    class Odd(FakeAPI):
        def __call__(self, method, url, headers, body):
            st, h, d = super().__call__(method, url, headers, body)
            if method == "POST":
                d = {**d, "model": f"m-{KEY}\x1b[2J" + "x" * 300, "provider": {"not": "a string"}}
            return st, h, d
    c = ep.ChatClient("http://127.0.0.1:9/v1", "gpt-4o", "openai", KEY, Odd())
    c.chat("hello")
    (m, prov), = c.reply_models
    assert KEY not in m and "\x1b" not in m and len(m) == ep.REPLY_CUT and prov is None


def test_at4_at_most_16_pairs_rest_in_other():
    pairs = [(f"m{i:02d}", None) for i in range(20)] + [("m00", None)]
    v = ep.reply_models_value(pairs)
    assert v["replies"] == 21 and len(v["models"]) == 16 and v["other"] == 4
    assert v["models"][0] == {"model": "m00", "provider": None, "count": 2}
    assert [m["model"] for m in v["models"][1:3]] == ["m01", "m02"]
    assert ep.reply_models_value([]) is None


# ---------------------------------------------------------------- AT5 (review M1, M2)
def test_at5_drift_neither_compares_nor_replaces_reply_models(lens):
    p, _ = probe(lens, "replies-switch")
    before = p.get(ep.REPLY_FIELD)
    res = lens.drift(p.id, transport=Stub("replies-switch"))
    sigs = {c["signal"] for c in res.changes} | {c.get("signal") for c in res.unchanged if isinstance(c, dict)}
    assert not any("repl" in str(s) for s in sigs)
    q = lens.get(p.id)
    assert q.get(ep.REPLY_FIELD) == before
    assert len(indicators(q)) == 1


def test_at5_unknown_model_fallback_is_not_recorded(lens):
    """The plain stub answers the `unknown_model` service probe (mll-no-such-model-0) with 200 and that id: a service
    probe goes through `_http`, never `_counted`, so it is not a reply of the run."""
    stub = Stub()
    p, _ = lens.probe(BASE, M, "openai", transport=stub, guardrails=False, intensity=8)
    sent = [b for m, u, h, b in stub.log if m == "POST" and isinstance(b, dict)
            and b.get("model") == "mll-no-such-model-0"]
    assert sent, "unknown_model was not sent at intensity 8"
    v = p.get(ep.REPLY_FIELD)
    assert {m["model"] for m in v["models"]} == {M}
    assert indicators(p) == []


def test_at5_media_is_not_recorded():
    api = FakeAPI()
    c = ep.ChatClient("http://127.0.0.1:9/v1", "gpt-4o", "openai", None, api)
    c._counted("/chat/completions", {"model": "gpt-4o", "messages": [{"role": "user", "content": "x"}]}, "media x",
               {"path": "x"}, timed=False)
    assert c.reply_models == []
    c.chat("hi")
    assert c.reply_models == [("gpt-4o-2024-08-06", None)]


def test_reply_models_field_rules():
    from modellens.schemas import PROFILE_FIELDS
    assert ep.REPLY_FIELD in PROFILE_FIELDS and ep.REPLY_FIELD in refine.LATEST_WINS
    assert ep.REPLY_FIELD in refine.MEASURED_ONLY and ("deployment", "reply_models") in cli.SKIP_IN_TABLE
