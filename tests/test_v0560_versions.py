# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.56.0: server self-description paths /api/version, /api/ps, /version."""
from __future__ import annotations

import json
import time

from click.testing import CliRunner

from modellens import cli, listing_paths as lp, service_probes as sp
from tests.test_v0410_listing_paths import BASE, KEY, Stub, lens  # noqa: F401  (fixture)

NEW = ["/api/version", "/api/ps", "/version"]


def test_v1_shipped_paths_root_only():
    paths = sp.load().listing_paths
    assert [p.path for p in paths][-3:] == NEW and all(p.base == "root" for p in paths[-3:])
    assert len(paths) == 16 and lp.MAX_PATHS == 24
    assert lp.applicable(paths, BASE + "/v1", "openai") == []          # base-relative: a /v1 base sends none of them


def test_v2_classify_versions():
    r = lp.classify(200, {}, {"version": "0.5.1"}, KEY)
    assert (r.cls, r.version, r.model) == ("server info", "0.5.1", None)
    r = lp.classify(200, {}, {"model_id": "m", "version": "2.4.0"}, KEY)
    assert (r.cls, r.model, r.version) == ("server info", "m", "2.4.0")
    for bad in ("9" * 10240, KEY, "1.0\x1b[31mred", "", " 1.0", "a b"):
        r = lp.classify(200, {}, {"version": bad}, KEY)
        assert r.cls == "other" and r.version is None, bad
    assert lp.classify(200, {}, {"version": 2}, KEY).cls == "other"


def test_v1_v3_version_host_rows_lines_and_loaded_ids(lens):
    st = Stub("paths-version")
    p, _ = lens.probe(BASE, "llama3:8b", "openai", no_key=True, transport=st)
    rows = {r["path"]: r for r in p.get("deployment.listing_paths")}
    assert rows["/api/version"]["class"] == "server info" and rows["/api/version"]["version"] == "0.5.1"
    assert rows["/version"]["version"] == "0.6.3"
    assert rows["/api/ps"]["class"] == "listing" and rows["/api/ps"]["count"] == 1
    assert lp.line(rows["/api/version"]) == "GET /api/version (no key): server info, version 0.5.1"
    # M3: the loaded models never feed available_models (the /api/tags catalogue does)
    assert p.get("deployment.available_models") == ["llama3:8b", "qwen2.5:0.5b"]
    assert all(e.source != "catalogue:/api/ps" for e in p.evidence)
    out = CliRunner().invoke(cli.main, ["--db", str(lens.store.path), "show", p.id]).output
    assert "GET /version (no key): server info, version 0.6.3" in out


def test_v3_model_and_version_line():
    row = {"path": "/info", "auth": "none", "status": 200, "class": "server info", "model": "m", "version": "2.4.0"}
    assert lp.line(row) == "GET /info (no key): server info, serves m, version 2.4.0"


def test_v2_hostile_versions_never_stored_or_printed(lens):
    p, _ = lens.probe(BASE, "m", "openai", no_key=True, transport=Stub("paths-version-hostile"))
    blob = json.dumps([e.model_dump() for e in p.evidence], default=str)
    assert "9" * 100 not in blob and "\x1b" not in blob and KEY not in blob
    assert not any(r.get("version") for r in p.get("deployment.listing_paths"))


def test_m1_versioned_catch_all_keeps_the_uniform_note(lens):
    p, _ = lens.probe(BASE, "m", "openai", no_key=True, transport=Stub("paths-version-uniform"))
    rows = p.get("deployment.listing_paths")
    assert {r["class"] for r in rows} == {"server info"} and all(r.get("uniform") for r in rows)
    ev = next(e for e in p.evidence if e.source == "catalogue:paths:none")
    assert "every path answered alike (HTTP 200)" in ev.note
    assert lp.uniform([{"status": 200, "class": "server info", "model": "m"}] * 3, ["d"] * 3) is False


def test_v2_classify_is_quick_on_large_inputs():
    big = {"version": "1." * 400_000, "x": ["y" * 1000] * 2000}
    t = time.perf_counter()
    assert lp.classify(200, {}, big, KEY).cls == "other"
    assert time.perf_counter() - t < 2.0


def test_m3_api_ps_alone_never_feeds_available_models():
    """Work review m2: with /api/ps the only listing, its ids still never reach available_models (the guard is what
    keeps them out; /api/tags in the stub run lists the same id, so that run cannot tell)."""
    ps = lp.Planned(id="api_ps", path="/api/ps", url=BASE + "/api/ps", sent="/api/ps")
    tags = lp.Planned(id="api_tags", path="/api/tags", url=BASE + "/api/tags", sent="/api/tags")
    res = lp.classify(200, {}, {"models": [{"name": "llama3:8b", "model": "llama3:8b"}]}, KEY)
    assert res.cls in lp.LISTING_CLASSES and res.ids == ["llama3:8b"]
    run = lp.PartRun(auth="none", results=[(ps, res)], sent=1)
    run.rows = [{"path": "/api/ps", "auth": "none", "status": 200, "class": res.cls, "count": 1}]
    fields = {e.field for e in lp.evidence([run], "llama3:8b", False)}
    assert "deployment.available_models" not in fields
    run2 = lp.PartRun(auth="none", results=[(tags, res)], sent=1, rows=run.rows)
    assert "deployment.available_models" in {e.field for e in lp.evidence([run2], "llama3:8b", False)}   # control


# ---------------------------------------------------------------- Q3 (owner "Yes, keyless only", 2026-12-08)
def test_q3_origin_root_keyless_only_for_a_base_with_a_path():
    paths = sp.load().listing_paths
    for base, style in ((BASE + "/v1", "openai"), (BASE + "/api/v1", "openai"), (BASE + "/v1", "anthropic")):
        nokey, key = lp.parts(paths, base, style, 2, keyed=True)
        assert [(p.sent, p.url) for p in nokey if p.id in lp.ROOT_KEYLESS] == [(x, BASE + x) for x in NEW], base
        assert not any(p.id in lp.ROOT_KEYLESS for p in key) and not any(p.sent in NEW for p in key), base
    assert lp.parts(paths, BASE + "/v1", "openai", 0, keyed=True) == ([], [])          # intensity 0: nothing
    nokey, _ = lp.parts(paths, BASE + "/v1", "openai", 0, keyed=False, no_key=True)     # --no-key: always keyless
    assert [p.sent for p in nokey] == NEW


def test_q3_overlay_entries_never_go_to_the_root():
    paths = list(sp.load().listing_paths) + [lp.ListingPath("mine", "/mine", "root"),
                                             lp.ListingPath("version", "/other", "root")]
    nokey, _ = lp.parts(paths, BASE + "/v1", "openai", 1, keyed=False)
    assert [p.sent for p in nokey if not p.sent.startswith("/v1")] == NEW


class _V1WithRoot:
    """A working OpenAI-style API at /v1 (FakeAPI) with an Ollama/vLLM-like root (the paths-version stub)."""

    def __init__(self):
        from modellens.testing import FakeAPI
        self.api, self.st, self.log = FakeAPI(), Stub("paths-version"), []

    def __call__(self, method, url, headers, body, **kw):
        self.log.append({"method": method, "url": url, "headers": dict(headers or {})})
        if url[len(BASE):] in NEW:
            return self.st(method, url, headers, body)
        return self.api(method, url, headers, body)


def test_q3_probe_of_a_v1_base_sends_the_root_paths_without_the_key(lens):
    st = _V1WithRoot()
    p, _ = lens.probe(BASE + "/v1", "llama3:8b", "openai", api_key=KEY, intensity=2, transport=st,
                      guardrails=False)
    assert any(KEY in json.dumps(x["headers"]) for x in st.log)                         # the keyed stages had it
    calls = [x for x in st.log if x["url"][len(BASE):] in NEW]
    assert sorted(x["url"][len(BASE):] for x in calls) == sorted(NEW)                   # once each
    assert not any(k.lower() in ("authorization", "x-api-key") for x in calls for k in x["headers"])
    assert not any(KEY in json.dumps(x["headers"]) for x in calls)
    rows = {r["path"]: r for r in p.get("deployment.listing_paths")}
    assert rows["/version"]["auth"] == "none" and rows["/version"]["version"] == "0.6.3"
    assert lp.line(rows["/api/version"]) == "GET /api/version (no key): server info, version 0.5.1"


def test_q3_plan_counts_them_with_credentials_none(lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = CliRunner().invoke(cli.main, ["--db", str(lens.store.path), "probe", BASE + "/v1", "--model", "m",
                                      "--intensity", "1", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    stages = {s["name"]: s for s in doc["targets"][0]["stages"]}
    st = stages[lp.STAGE_NOKEY]
    assert st["requests_min"] == st["requests_max"] == 3 and st["credentials"] == "none", st
    assert lp.STAGE_KEY not in stages                                   # intensity 1: no keyed part at all
