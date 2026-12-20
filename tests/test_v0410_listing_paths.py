# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.41.0: generic listing paths (with)."""
from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, hooks, listing_paths as lp, service_probes as sp
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
KEY = "sk-paths-0123456789abcdefghij"
BASE = "http://testserver"
SHIPPED = ["/foundation-models", "/inference-profiles", "/api/tags", "/api/v1/models", "/v1/models", "/openai/models",
           "/public/v1/models",
           # v0.46.0 (L4): six more root paths
           "/openai/v1/models", "/v1beta/models", "/api/v0/models", "/model/info", "/info", "/props",
           # v0.56.0 (V1, recorded exception): three server self-description paths
           "/api/version", "/api/ps", "/version"]
N = len(SHIPPED)


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    """A stub mode in-process, as the real transport sees it (headers sent, no redirect followed, the 8 MiB cap)."""

    def __init__(self, mode, redirect_to="http://127.0.0.1:9"):
        from starlette.testclient import TestClient
        ts = _server()
        self.c = TestClient(ts.make_stub_app(mode=mode, max_requests=1000, redirect_to=redirect_to))
        self.log = []

    def __call__(self, method, url, headers, body, **kw):
        self.log.append({"method": method, "url": url, "headers": dict(headers or {})})
        if not url.startswith(BASE):
            raise AssertionError(f"request left the stub: {url}")
        r = self.c.request(method, url[len(BASE):], headers=headers, json=body, follow_redirects=False)
        raw, cut = ep.read_capped([r.content])
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)

    def path_calls(self, keyed=None):
        out = [x for x in self.log if x["method"] == "GET" and x["url"][len(BASE):] in SHIPPED]
        if keyed is not None:
            out = [x for x in out if _keyed(x["headers"]) == keyed]
        return out


def _keyed(h) -> bool:
    return any(k.lower() in ("authorization", "x-api-key") for k in h)


class RootAPI(FakeAPI):
    """FakeAPI on a root base: /models lists, every other GET is a 404 (a /models listing with a working chat)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls = []

    def __call__(self, method, url, headers, body, **kw):
        self.calls.append((method, url, dict(headers or {})))
        if method == "GET" and not url.endswith("/models"):
            return 404, {}, {"_text": "404 page not found"}
        if method == "GET" and url.split("://", 1)[1].count("/") > 1:     # /v1/models etc.: not a listing here
            return 404, {}, {"_text": "404 page not found"}
        return super().__call__(method, url, headers, body)


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    z = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield z
    z.close()


def _probe(lens, transport, model="acme.text-alpha-v1:0", **kw):
    kw.setdefault("guardrails", False)
    pass
    return lens.probe(BASE, model, "openai", transport=transport, **kw)


# ================================================================ AT1 validator and overlay

def _doc(entries):
    import yaml
    doc = yaml.safe_load(sp.FILE.read_text())
    doc["listing_paths"] = entries
    return doc


@pytest.mark.parametrize("entry", [
    {"id": "a", "path": "models2"}, {"id": "a", "path": "/x/../y"}, {"id": "a", "path": "/x//y"},
    {"id": "a", "path": "/x?y=1"}, {"id": "a", "path": "/x#f"}, {"id": "a", "path": "/models"},
    {"id": "a", "path": "/models/list"}, {"id": "a", "path": "/" + "x" * 80}, {"id": "a", "path": "/x y"},
    {"id": "a", "path": "/x%2e"}, {"id": "A", "path": "/x"}, {"id": "a", "path": "/x", "base": "host"},
    {"id": "a", "path": "/x", "extra": 1}, {"id": "a", "path": "/./x"}, {"id": "a", "path": "/"}])
def test_at1_bad_entries_refuse_the_file(entry):
    with pytest.raises(sp.SignatureFileError):
        sp.validate(_doc([entry]))


def test_at1_duplicates_refuse_and_the_shipped_file_validates():
    with pytest.raises(sp.SignatureFileError):
        sp.validate(_doc([{"id": "a", "path": "/x"}, {"id": "a", "path": "/y"}]))
    with pytest.raises(sp.SignatureFileError):
        sp.validate(_doc([{"id": "a", "path": "/x"}, {"id": "b", "path": "/x"}]))
    spec = sp.load()
    assert [p.path for p in spec.listing_paths] == SHIPPED and N == 16     # 46.0 (L4): 7 -> 13; v0.56.0: 16
    assert spec.listing_paths[6] == lp.ListingPath("public_v1_models", "/public/v1/models", "root")
    assert {p.base for p in spec.listing_paths} == {"root"}


def test_at1_bad_shipped_file_refuses_before_any_request(tmp_path, monkeypatch, lens):
    bad = tmp_path / "sp.yaml"
    import yaml
    bad.write_text(yaml.safe_dump(_doc([{"id": "a", "path": "/models"}])))
    monkeypatch.setattr(sp, "FILE", bad)
    api = RootAPI()
    with pytest.raises(sp.SignatureFileError):
        _probe(lens, api, intensity=1, api_key=KEY)
    assert api.calls == []


def _overlay(home: Path, text: str):
    home.mkdir(parents=True, exist_ok=True)
    (home / "listing_paths.yaml").write_text(text)


def test_at1_overlay_adds_skips_and_warns(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    assert lp.load() == (tuple(sp.load().listing_paths), [])
    _overlay(home, "listing_paths:\n  - {id: mine, path: /catalog}\n  - {id: tags, path: /api/tags}\n"
                   "  - {id: foundation_models, path: /other}\n")
    paths, warns = lp.load()
    assert [p.path for p in paths] == SHIPPED + ["/catalog"] and warns == []
    assert paths[-1].base == "any"
    for bad in ("listing_paths:\n  - {id: x, path: /models/x}\n", "nope: 1\n", "listing_paths: [1]\n",
                "listing_paths:\n  - {id: x, path: /keys/sk-abcdefghijklmnop0123}\n", ": : :\n"):
        _overlay(home, bad)
        paths, warns = lp.load()
        assert [p.path for p in paths] == SHIPPED and len(warns) == 1 and "overlay ignored" in warns[0]
    _overlay(home, "listing_paths:\n" + "".join(f"  - {{id: p{i}, path: /p{i}}}\n" for i in range(12)))
    paths, warns = lp.load()
    assert len(paths) == lp.MAX_PATHS and paths[-1].path == "/p7"       # v0.56.0: 16 shipped + 8 of 12
    assert len(warns) == 1 and "4 listing path(s) past the limit of 24 dropped" in warns[0]


def test_at1_overlay_read_once_per_command(tmp_path, monkeypatch):
    calls = []
    real = lp.load
    monkeypatch.setattr(lp, "load", lambda *a, **k: calls.append(1) or real(*a, **k))
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.setattr(ep, "requests_transport", Stub("paths-dict"))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", BASE, "--model", "m",
                                      "--intensity", "2", "--guardrail-level", "0"])
    assert r.exit_code == 1, r.output
    assert len(calls) == 1


# ================================================================ AT2 counts and plans

@pytest.mark.parametrize("intensity,nokey,keyed", [(0, 0, 0), (1, N, 0), (2, N, N), (3, N, N)])
def test_at2_counts_keyed(lens, intensity, nokey, keyed):
    st = Stub("paths-dict")
    if intensity == 0:
        with pytest.raises(RuntimeError) as ei:             # no listing-path stage: the 0.40.0 error, nothing stored
            _probe(lens, st, intensity=0, api_key=KEY)
        assert not isinstance(ei.value, ep.ChatNotFound)
    else:
        with pytest.raises(ep.ChatNotFound):
            _probe(lens, st, intensity=intensity, api_key=KEY)
    assert len(st.path_calls(keyed=False)) == nokey and len(st.path_calls(keyed=True)) == keyed


def test_at2_no_key_sends_n_and_no_credential(lens):
    st = Stub("paths-dict")
    p, d = lens.probe(BASE, "m", "openai", api_key=KEY, no_key=True, transport=st)
    assert len(st.path_calls()) == N and not any(_keyed(x["headers"]) for x in st.log)
    assert KEY not in json.dumps(st.log)
    assert d["listing_paths"] == {"none": N} and d["calls"] == N + 1
    assert [r["class"] for r in p.get("deployment.listing_paths")] == ["auth required"] * 2 + ["not found"] * (N - 2)


def test_at2_no_key_without_a_key_set_is_keyed_false(lens):
    st = Stub("paths-dict")
    with pytest.raises(ep.ChatNotFound):
        _probe(lens, st, intensity=2)                 # no key at all: the keyed part is not sent
    assert len(st.path_calls(keyed=False)) == N and not st.path_calls(keyed=True)


class Rec:
    version, api = "0.0.1", 2

    def __init__(self):
        self.name, self.plans = "rec", []

    def before_requests(self, plan):
        self.plans.append(plan)


@pytest.fixture
def rec(monkeypatch):
    from modellens import plugins
    r = Rec()
    monkeypatch.setattr(plugins, "active", lambda: [r])
    return r


def _stage_counts(plan):
    return {s.name: (s.requests_min, s.requests_max) for s in plan.stages}


def test_at2_plugin_plan_and_plan_only_match(lens, rec, tmp_path, monkeypatch):
    st = Stub("paths-dict")
    with pytest.raises(ep.ChatNotFound):
        _probe(lens, st, intensity=2, api_key=KEY)
    c = _stage_counts(rec.plans[-1])
    assert c[lp.STAGE_NOKEY] == (N, N) and c[lp.STAGE_KEY] == (N, N)
    names = [s.name for s in rec.plans[-1].stages]
    assert names[:4] == ["keyless", lp.STAGE_NOKEY, "models", lp.STAGE_KEY] and names[4] == "sampling check"
    lens.probe(BASE, "m", "openai", no_key=True, transport=st)
    assert _stage_counts(rec.plans[-1]) == {"keyless": (1, 1), lp.STAGE_NOKEY: (N, N)}
    # --plan-only: the same counts, nothing sent
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    st2 = Stub("paths-dict")
    monkeypatch.setattr(ep, "requests_transport", st2)
    db = str(tmp_path / "db.sqlite")
    r = CliRunner().invoke(cli.main, ["--db", db, "probe", BASE, "--model", "m", "--intensity", "2", "--plan-only",
                                      "--json"])
    doc = json.loads(r.stdout)
    stages = {s["name"]: s for s in doc["targets"][0]["stages"]}
    assert stages[lp.STAGE_NOKEY]["requests_min"] == N and stages[lp.STAGE_NOKEY]["credentials"] == "none"
    assert stages[lp.STAGE_KEY]["requests_max"] == N and stages[lp.STAGE_KEY]["credentials"] == "key"
    r = CliRunner().invoke(cli.main, ["--db", db, "probe", BASE, "--no-key", "--plan-only", "--json"])
    stages = {s["name"]: s for s in json.loads(r.stdout)["targets"][0]["stages"]}
    assert stages[lp.STAGE_NOKEY]["requests_min"] == N
    assert st2.log == []


def test_at2_plan_line_names_both_stages():
    text = ep.plan_line("probe", ep.expected_requests(False, paths_nokey=7, paths_key=7, keyless=1))
    assert "keyless 1, listing paths (no key) 7, models 1+, listing paths 7, sampling check" in text
    assert ep.keyless_plan_text(1, 7) == "probe: at least 8 HTTP requests (keyless 1, listing paths (no key) 7)"
    assert ep.keyless_plan_text(1) == "probe: at least 1 HTTP request (keyless 1)"        # v0.43.4 (B5): the noun


@pytest.mark.parametrize("base,style,n", [
    ("http://h:1", "openai", N), ("http://h:1/", "openai", N), ("http://h:1/v1", "openai", 0),
    ("https://openrouter.ai/api/v1", "openai", 0), ("http://h:1", "anthropic", 0), ("http://u:p@h:1?x=1", "openai", N)])
def test_at2_m1_paths_relative_to_the_request_base(base, style, n):
    planned = lp.applicable(sp.load().listing_paths, base, style)
    assert len(planned) == n
    for pl in planned:
        assert "@" not in pl.url and "?" not in pl.url
        assert ep.prepared_under_base("http://h:1", pl.url)


def test_at2_m1_any_entries_and_own_segment():
    paths = [lp.ListingPath("a", "/catalog", "any"), lp.ListingPath("b", "/v1/catalog", "any"),
             lp.ListingPath("c", "/tags", "root")]
    got = lp.applicable(paths, "http://h:1/v1", "openai")
    assert [(x.sent, x.url) for x in got] == [("/v1/catalog", "http://h:1/v1/catalog")]
    assert [x.sent for x in lp.applicable(paths, "http://h:1/x", "anthropic")] == ["/x/v1/catalog"]


# ================================================================ AT3 classification

def _items(key, n=3):
    return [{key: f"m{i}"} for i in range(n)]


@pytest.mark.parametrize("status,headers,body,cls", [
    (200, {}, {"data": _items("id")}, "listing"),
    (200, {}, _items("modelId"), "listing"),
    (200, {}, {"modelSummaries": _items("modelId")}, "listing"),
    (200, {}, {"models": _items("model_id")}, "listing"),
    (200, {}, {"models": _items("model")}, "listing"),
    (200, {}, {"models": _items("name")}, "listing"),
    (200, {}, {"x": _items("inferenceProfileId"), "nextToken": "t"}, "listing (first page)"),
    (200, {}, {"object": "list", "data": _items("slug"), "has_more": True}, "listing (first page)"),
    (200, {}, {"data": _items("id"), "has_more": False, "next": None}, "listing"),
    (200, {}, {"data": []}, "listing (empty)"),
    (200, {}, [], "listing (empty)"),
    (200, {}, {"errors": _items("name")}, "other"),
    (200, {}, {"detail": _items("id")}, "other"),
    (200, {}, {"a": _items("id"), "b": _items("id")}, "other"),
    (200, {}, {"data": [{"id": 1}, {"id": 2}]}, "other"),
    (200, {}, {"data": [{"id": "a"}] + [{"x": 1}] * 2}, "other"),
    (200, {}, {"data": ["a", "b"]}, "other"),
    (401, {}, {}, "auth required"), (403, {}, {"message": "nope"}, "auth required"),
    (400, {}, {"message": "Missing Authentication Token"}, "auth required"),
    (400, {}, {"error": {"message": "max_tokens too large"}}, "other"),
    (400, {"www-authenticate": "Bearer"}, {}, "auth required"),
    (422, {}, {"error": "invalid signature"}, "auth required"),
    (404, {}, {}, "not found"), (405, {}, {}, "method not allowed"), (410, {}, {}, "not found"),   # v0.46.0 (L1)
    (302, {"location": "http://x/"}, {}, "redirect"), (307, {}, {}, "redirect"),
    (429, {}, {"error": "tokens per minute"}, "rate limited"),
    (500, {}, {}, "error"), (503, {}, {"data": _items("id")}, "error"),
    (200, {}, {"_text": "<html>"}, "other"), (200, {}, {"_text": "x", "_truncated": True}, "error"),   # v0.46.0 (L2)
    (None, {}, None, "error"), (204, {}, {}, "other"), (101, {}, {}, "other")])
def test_at3_classes(status, headers, body, cls):
    r = lp.classify(status, headers, body, KEY)
    assert r.cls == cls


def test_at3_listing_details_and_cleaning():
    r = lp.classify(200, {}, {"modelSummaries": [{"modelId": "a\x1bb"}, {"modelId": KEY}, {"modelId": "x" * 201},
                                                 {"modelId": "ok"}, {"modelId": "ok"}]}, KEY)
    assert (r.cls, r.count, r.list_key, r.id_key) == ("listing", 5, "modelSummaries", "modelId")
    assert r.ids == ["a\\x1bb", "***", "ok"]
    assert lp.classify(200, {}, [{"id": "q"}], None).list_key is None
    assert lp.classify("200", {}, {}, None).cls == "error"          # never raises on odd input
    assert lp.classify(200, None, {"data": [{"id": "a"}, {"id": None}] * 1}, None).cls == "other"


@pytest.mark.quiet   # v0.64.0 (backlog 263): a wall-clock budget; run it alone, not under parallel-suite contention
def test_at3_time_boxed_hostile_bodies():
    t0 = time.perf_counter()
    deep = ep.parse_body(b"[" * 600 + b"]" * 600, False)
    assert lp.classify(200, {}, deep, KEY).cls == "other"     # v0.46.0 (L2): text, not JSON
    big = b'{"data":[' + b'{"id":"m"},' * 800_000 + b'{"id":"z"}]}'
    assert len(big) > 8 * 1024 * 1024
    raw, cut = ep.read_capped([big])
    assert lp.classify(200, {}, ep.parse_body(raw, cut), KEY).cls == "error"
    ok = ep.parse_body(b'{"data":[' + b'{"id":"m"},' * 500_000 + b'{"id":"z"}]}', False)
    r = lp.classify(200, {}, ok, KEY)
    assert r.cls == "listing" and len(r.ids) == 2
    long_text = {"message": "a" * (8 * 1024 * 1024)}
    assert lp.classify(400, {}, long_text, KEY).cls == "other"
    assert time.perf_counter() - t0 < 10


# ================================================================ AT4 evidence and D3, AT10 (M2)

def test_at4_at10_paths_dict_keyed_intensity_2(lens):
    st = Stub("paths-dict")
    with pytest.raises(ep.ChatNotFound) as ei:
        _probe(lens, st, intensity=2, api_key=KEY)
    exc = ei.value
    assert exc.status == 404 and exc.profile_id
    p = lens.get(exc.profile_id)
    rows = p.get("deployment.listing_paths")
    assert len(rows) == 2 * N
    assert [r["auth"] for r in rows] == ["key"] * N + ["none"] * N
    keyed = {r["path"]: r for r in rows if r["auth"] == "key"}
    assert keyed["/foundation-models"] == {"path": "/foundation-models", "auth": "key", "status": 200,
                                           "class": "listing", "count": 3, "list_key": "modelSummaries",
                                           "id_key": "modelId"}
    assert keyed["/inference-profiles"]["class"] == "listing (first page)"
    assert keyed["/api/tags"]["class"] == "not found"
    assert {r["class"] for r in rows if r["auth"] == "none"} == {"auth required", "not found"}
    ts = _server()
    assert p.get("deployment.available_models") == list(ts.PATHS_DICT_MODELS)
    am = next(e for e in p.evidence if e.field == "deployment.available_models")
    assert (am.source, am.confidence) == ("catalogue:/foundation-models", 0.6)
    notes = " ".join(e.note or "" for e in p.evidence)
    assert lp.NO_CHAT_NOTE in notes and "model under test listed at GET /foundation-models" in notes


def test_at10_cli_exit_1_and_message(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.setattr(ep, "requests_transport", Stub("paths-dict"))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", BASE, "--model", "m",
                                      "--intensity", "1", "--guardrail-level", "0"])
    assert r.exit_code == 1
    assert "no chat API answered at this base (HTTP 404 on the first chat); what it learned before is stored" in r.output


def test_at10_other_first_chat_errors_unchanged(lens):
    class E500(RootAPI):
        def __call__(self, method, url, headers, body, **kw):
            if method == "POST":
                return 500, {}, {"error": "boom"}
            return super().__call__(method, url, headers, body)
    with pytest.raises(RuntimeError) as ei:
        _probe(lens, E500(), intensity=2, api_key=KEY)
    assert not isinstance(ei.value, ep.AuthRejected)
    assert lens.store.find_by_target("endpoint", BASE, "acme.text-alpha-v1:0") is None


def test_at4_models_listing_wins_and_replaces(lens):
    api = RootAPI(served="acme.text-alpha-v1:0")
    p, d = _probe(lens, api, intensity=2, api_key=KEY)
    assert p.get("deployment.available_models") == ["acme.text-alpha-v1:0", "other-model"]
    assert not any(e.source.startswith("catalogue:/") for e in p.evidence)
    assert len(p.get("deployment.listing_paths")) == 2 * N and d["listing_paths"] == {"none": N, "key": N}
    # a catalogue-only run, then a /models run on the same profile: the catalogue ids go
    lens2_p = None
    with pytest.raises(ep.ChatNotFound) as ei:
        _probe(lens, Stub("paths-dict"), intensity=2, api_key=KEY)
    lens2_p = lens.get(ei.value.profile_id)
    assert lens2_p.id == p.id
    assert lens2_p.get("deployment.available_models") == ["acme.text-alpha-v1:0", "other-model"]    # /models wins
    assert any(e.source == "catalogue:/foundation-models" for e in lens2_p.evidence)
    p3, _ = _probe(lens, RootAPI(served="acme.text-alpha-v1:0"), intensity=0, api_key=KEY)
    assert not any(e.source.startswith("catalogue:/") for e in p3.evidence)
    assert p3.get("deployment.listing_paths")                     # rows kept: this run sent no part


def test_at4_paths_tags_no_key_fills_available_models(lens):
    p, _ = lens.probe(BASE, None, "openai", no_key=True, transport=Stub("paths-tags"))
    assert p.get("deployment.available_models") == ["llama3:8b", "qwen2.5:0.5b"]
    am = next(e for e in p.evidence if e.field == "deployment.available_models")
    assert am.source == "catalogue:/api/tags" and "(no key)" in am.note
    row = next(r for r in p.get("deployment.listing_paths") if r["path"] == "/api/tags")
    assert row["list_key"] == "models" and row["id_key"] == "name" and row["count"] == 2


# ================================================================ AT5 safety

def test_at5_hostile(lens, tmp_path, monkeypatch):
    st = Stub("paths-hostile", redirect_to="http://127.0.0.1:9")
    with pytest.raises(ep.ChatNotFound) as ei:
        _probe(lens, st, intensity=2, api_key=KEY)
    assert all(x["url"].startswith(BASE + "/") for x in st.log)          # the 302 target was never asked
    assert not any("stolen" in x["url"] for x in st.log)
    p = lens.get(ei.value.profile_id)
    cls = {(r["path"], r["auth"]): r["class"] for r in p.get("deployment.listing_paths")}
    assert cls[("/foundation-models", "key")] == "error" and cls[("/inference-profiles", "key")] == "other"   # v0.46.0 (L2)
    assert cls[("/api/v1/models", "key")] == "redirect" and cls[("/v1/models", "key")] == "other"   # v0.46.0 (L2)
    assert cls[("/openai/models", "key")] == "other" and cls[("/api/tags", "key")] == "listing"
    ids = p.get("deployment.available_models")
    ts = _server()
    blob = json.dumps([e.model_dump() for e in p.evidence])
    assert ts.PATHS_KEY_SHAPED not in blob and "\x1b" not in blob and "\x07" not in blob
    assert ids[0] == "plain-model" and len(ids) == 4 and all(len(i) <= 200 for i in ids)
    for x in st.log:                                      # the key only on keyed requests, only to the base origin
        if _keyed(x["headers"]):
            assert x["url"].startswith(BASE + "/")
    assert len([x for x in st.path_calls() if _keyed(x["headers"])]) == N
    shown = CliRunner().invoke(cli.main, ["--db", str(lens.store.path), "show", p.id]).output
    assert ts.PATHS_KEY_SHAPED not in shown and "\x1b" not in shown


def test_at5_429_ends_the_part(lens):
    class Limited(RootAPI):
        def __call__(self, method, url, headers, body, **kw):
            if url.endswith("/inference-profiles"):
                self.calls.append((method, url, dict(headers or {})))
                return 429, {}, {"error": "slow down"}
            return super().__call__(method, url, headers, body)
    api = Limited(served="m")
    p, d = _probe(lens, api, model="m", intensity=1, api_key=KEY)
    rows = p.get("deployment.listing_paths")
    assert [r["class"] for r in rows] == ["not found", "rate limited"] and d["listing_paths"] == {"none": 2}
    ev = next(e for e in p.evidence if e.source == "catalogue:paths:none")
    assert f"stopped at HTTP 429 on GET /inference-profiles; {N - 2} path(s) not sent" in ev.note


def test_at5_bundles_never_carry_listing_paths(lens, tmp_path):
    out = tmp_path / "contrib"
    out.mkdir()
    p, d = _probe(lens, RootAPI(served="m"), model="m", intensity=2, api_key=KEY, contribute=str(out),
                  contributor="t")
    text = Path(d["contribution"]).read_text()
    for path in SHIPPED[:4]:
        assert path not in text


# ================================================================ AT6 carry and partial (M4)

def _rows(p):
    return [(r["path"], r["auth"], r["class"]) for r in p.get("deployment.listing_paths") or []]


def test_at6_intensity_0_and_no_key_carry(lens):
    p, _ = _probe(lens, RootAPI(served="m"), model="m", intensity=2, api_key=KEY)
    before = _rows(p)
    assert len(before) == 2 * N
    p, _ = _probe(lens, RootAPI(served="m"), model="m", intensity=0, api_key=KEY)
    assert _rows(p) == before
    p, _ = lens.probe(BASE, "m", "openai", no_key=True, transport=Stub("paths-dict"))      # keyless rows replaced
    rows = _rows(p)
    assert rows[:N] == before[:N] and [r[2] for r in rows[N:]] == ["auth required"] * 2 + ["not found"] * (N - 2)
    p, _ = _probe(lens, RootAPI(served="m"), model="m", intensity=1, api_key=KEY)          # keyed rows still kept
    assert _rows(p)[:N] == before[:N]


def test_at6_401_keeps_this_runs_rows_on_an_existing_profile(lens):
    p0, _ = _probe(lens, RootAPI(served="m"), model="m", intensity=0, api_key=KEY)
    assert p0.get("deployment.listing_paths") is None

    class Reject(RootAPI):
        def __call__(self, method, url, headers, body, **kw):
            if method == "POST":
                return 401, {}, {"error": {"message": "bad key"}}
            return super().__call__(method, url, headers, body)
    with pytest.raises(ep.AuthRejected) as ei:
        _probe(lens, Reject(served="m"), model="m", intensity=2, api_key=KEY)
    assert not isinstance(ei.value, ep.ChatNotFound)
    p = lens.get(ei.value.profile_id)
    assert p.id == p0.id and len(_rows(p)) == 2 * N
    assert p.get("deployment.sampling_control") == p0.get("deployment.sampling_control")


def test_at6_merge_union_keyed_first_and_refine_refused(lens, tmp_path, monkeypatch):
    from modellens.refine import merge
    a = Evidence(field="deployment.listing_paths", value=[{"path": "/a", "auth": "none"}], confidence=0.9,
                 source="catalogue:paths:none")
    b = Evidence(field="deployment.listing_paths", value=[{"path": "/a", "auth": "key"}], confidence=0.9,
                 source="catalogue:paths:key")
    u = Evidence(field="deployment.listing_paths", value=[], confidence=1.0, source="user")
    got = merge([a, b, u])["deployment.listing_paths"]
    assert [r["auth"] for r in got.value] == ["key", "none"] and got.sources == ["catalogue:paths:key",
                                                                                 "catalogue:paths:none"]
    p, _ = _probe(lens, RootAPI(served="m"), model="m", intensity=1, api_key=KEY)
    db = str(lens.store.path)
    for args in (["--set", 'deployment.listing_paths=[]'], ["--unset", "deployment.listing_paths"]):
        r = CliRunner().invoke(cli.main, ["--db", db, "refine", p.id, *args])
        assert r.exit_code == 2 and "measured bookkeeping" in r.output


def test_at6_plugin_cannot_claim_the_prefix():
    from modellens.refine import CORE_SOURCE_PREFIXES
    from modellens.service import _plugin_source
    assert "catalogue" in CORE_SOURCE_PREFIXES and not _plugin_source("catalogue:paths:key")


# ================================================================ AT7 output, doctor

def test_at7_show_block_and_json(lens, tmp_path):
    with pytest.raises(ep.ChatNotFound) as ei:
        _probe(lens, Stub("paths-dict"), intensity=2, api_key=KEY)
    db = str(lens.store.path)
    out = CliRunner().invoke(cli.main, ["--db", db, "show", ei.value.profile_id]).output
    lines = out.splitlines()
    i = lines.index("  listing paths:")
    block = lines[i + 1:i + 1 + 2 * N]
    assert block[0] == "    GET /foundation-models (key): listing, 3 items under modelSummaries.modelId"
    assert "    GET /inference-profiles (key): listing (first page), 2 items under " \
           "inferenceProfileSummaries.inferenceProfileId" in block
    assert "    GET /foundation-models (no key): auth required (HTTP 403)" in block
    assert "    GET /api/tags (key): not found (HTTP 404)" in block
    assert "listing_paths" not in out
    doc = json.loads(CliRunner().invoke(cli.main, ["--db", db, "show", ei.value.profile_id, "--format",
                                                   "json"]).stdout)
    assert len(doc["fields"]["deployment.listing_paths"]["value"]) == 2 * N


def test_at7_doctor_names_the_overlay(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    db = str(tmp_path / "db.sqlite")
    assert "Listing paths overlay" not in CliRunner().invoke(cli.main, ["--db", db, "doctor"]).output
    _overlay(home, "listing_paths:\n  - {id: mine, path: /catalog}\n")
    out = CliRunner().invoke(cli.main, ["--db", db, "doctor"]).output
    assert f"Listing paths overlay: {home / 'listing_paths.yaml'} (1 path added)" in out and "/catalog" not in out
    _overlay(home, "nope: 1\n")
    assert "(ignored: does not validate)" in CliRunner().invoke(cli.main, ["--db", db, "doctor"]).output


def test_at7_overlay_path_is_sent(lens, tmp_path, monkeypatch):
    _overlay(tmp_path / "home", "listing_paths:\n  - {id: mine, path: /catalog, base: root}\n")
    api = RootAPI(served="m")
    p, d = _probe(lens, api, model="m", intensity=1, api_key=KEY)
    assert d["listing_paths"] == {"none": N + 1}
    assert any(u == BASE + "/catalog" for _, u, _ in api.calls)


# ================================================================ AT8 drift, AT11 (M3)

def test_at8_drift_sends_no_listing_path_request(lens):
    p, _ = _probe(lens, RootAPI(served="m"), model="m", intensity=2, api_key=KEY)
    api = RootAPI(served="m")
    lens.drift(p.id, transport=api, api_key=KEY)
    assert not any(u[len(BASE):] in SHIPPED for _, u, _ in api.calls)
    assert len(lens.get(p.id).get("deployment.listing_paths")) == 2 * N


def test_m5_drift_drops_catalogue_ids_when_models_lists(lens):
    with pytest.raises(ep.ChatNotFound) as ei:
        _probe(lens, Stub("paths-dict"), intensity=2, api_key=KEY)
    from modellens import drift
    p = lens.get(ei.value.profile_id)
    listing = [Evidence(field="deployment.available_models", value=["x"], confidence=0.9,
                        source="endpoint:GET /models")]
    drift.replace_stages(p, {"listing": listing})
    assert not any(e.source.startswith("catalogue:/") for e in p.evidence)
    p = lens.get(ei.value.profile_id)
    drift.replace_stages(p, {"listing": None})
    assert any(e.source.startswith("catalogue:/") for e in p.evidence)


def test_at11_first_chat_reuse_and_route_unchanged():
    def run(paths):
        api = RootAPI(served="m")
        ev, d = ep.detect_endpoint(BASE, "m", "openai", KEY, False, api, intensity=3, lpaths=paths)
        return ev, d
    ev0, d0 = run(())
    ev1, d1 = run(None)
    assert d1["listing_paths"] == {"none": N, "key": N} and "listing_paths" not in d0
    pick = lambda ev: sorted((e.field, json.dumps(e.value, sort_keys=True), e.source) for e in ev  # noqa: E731
                             if e.source.startswith(("sigprobe:", "route:", "endpoint:")))
    assert pick(ev0) == pick(ev1)
    assert d0["service_probe"]["matched"] == d1["service_probe"]["matched"]
    assert d0["service_probe"]["sent"] == d1["service_probe"]["sent"]


def test_m3_path_replies_kept_apart():
    api = RootAPI(served="m")
    c = ep.client_for(BASE, "m", "openai", KEY, api)
    run = lp.run_part(c, lp.applicable(sp.load().listing_paths, BASE, "openai"), keyed=True)
    assert run.sent == N and len(c.path_replies) == N and c.replies == [] and c.path_sent == N
    assert all(r["auth"] is True for r in c.path_replies)


# ================================================================ fixes (M1, m1)

def test_rev_m1_list_key_is_cleaned_like_ids(lens):
    r = lp.classify(200, {}, {KEY: [{"id": "a"}]}, KEY)
    assert r.cls == "listing" and KEY not in str(r.list_key) and r.list_key == "***"
    r = lp.classify(200, {}, {"k" * 100_000: [{"id": "a"}]}, KEY)
    assert r.cls == "listing" and len(r.list_key) <= lp.ID_MAX
    r = lp.classify(200, {}, {"a\x1bb": []}, KEY)
    assert r.cls == "listing (empty)" and r.list_key == "a\\x1bb"
    r = lp.classify(200, {}, {"": [{"id": "a"}]}, KEY)
    assert r.cls == "listing" and r.list_key is None

    class KeyedList(RootAPI):
        def __call__(self, method, url, headers, body, **kw):
            if url.endswith("/api/tags"):
                return 200, {}, {KEY: [{"name": "m-1"}], "y" * 100_000: "x"}
            return super().__call__(method, url, headers, body)
    p, _ = _probe(lens, KeyedList(served="m"), model="m", intensity=1, api_key=KEY)
    assert KEY not in json.dumps([e.model_dump() for e in p.evidence], default=str)
    row = next(r for r in p.get("deployment.listing_paths") if r["path"] == "/api/tags")
    assert row["list_key"] == "***"
    out = CliRunner().invoke(cli.main, ["--db", str(lens.store.path), "show", p.id]).output
    assert KEY not in out and "GET /api/tags (no key): listing, 1 item under ***.name" in out


def test_rev_m1_overlay_size_checked_before_reading(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    _overlay(home, "listing_paths: []\n" + "#" * (lp.OVERLAY_MAX_BYTES + 1))
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: (_ for _ in ()).throw(AssertionError("read whole"))
                        if self.name == "listing_paths.yaml" else real(self))
    paths, warns = lp.load()
    assert [p.path for p in paths] == SHIPPED and len(warns) == 1 and "larger than" in warns[0]
