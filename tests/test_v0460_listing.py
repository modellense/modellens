# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.46.0: listing-path answers."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, listing_paths as lp, service_probes as sp
from modellens.detectors import endpoint as ep
from tests.test_v0410_listing_paths import BASE, KEY, Stub, lens  # noqa: F401  (fixture)

N = 16      # v0.56.0 (recorded exception): 13 -> 16 shipped paths


# ---------------------------------------------------------------- AT1 L1/L2
@pytest.mark.parametrize("status,body,cls", [
    (405, {"detail": "Method Not Allowed"}, "method not allowed"), (404, {}, "not found"), (410, {}, "not found"),
    (200, {"_text": "<html>hi</html>"}, "other"), (200, {"_text": "x", "_truncated": True}, "error")])
def test_at1_classes(status, body, cls):
    assert lp.classify(status, {}, body, KEY).cls == cls
    assert cls in lp.CLASSES


def test_at1_line_says_method_not_allowed():
    row = {"path": "/x", "auth": "none", "status": 405, "class": "method not allowed"}
    assert lp.line(row) == "GET /x (no key): method not allowed (HTTP 405)"


# ---------------------------------------------------------------- AT2 L3
def _rows(statuses, cls="method not allowed"):
    return [{"path": f"/p{i}", "auth": "none", "status": s, "class": cls} for i, s in enumerate(statuses)]


def test_at2_uniform_rules():
    assert lp.uniform(_rows([405] * 3), ["d"] * 3)
    assert not lp.uniform(_rows([405] * 2), ["d"] * 2)                       # fewer than 3
    assert not lp.uniform(_rows([405] * 3), ["d", "d", "e"])                 # two bodies
    assert not lp.uniform(_rows([405, 405, 404]), ["d"] * 3)                 # two statuses
    assert not lp.uniform(_rows([404] * 3, "not found"), ["d"] * 3)          # an honest "not found"
    assert not lp.uniform(_rows([None] * 3, "error"), ["d"] * 3)             # transport errors
    assert not lp.uniform(_rows([503] * 3, "error"), ["d"] * 3)
    assert not lp.uniform(_rows([401] * 3), ["d", None, "d"])
    assert lp.uniform(_rows([401] * 3, "auth required"), ["d"] * 3)


def test_at2_uniform_host_rows_and_show_note(lens, tmp_path):
    st = Stub("paths-uniform")
    p, d = lens.probe(BASE, "m", "openai", no_key=True, transport=st)
    rows = p.get("deployment.listing_paths")
    assert len(rows) == N and d["calls"] == N + 1
    assert {r["class"] for r in rows} == {"method not allowed"} and all(r["uniform"] is True for r in rows)
    ev = next(e for e in p.evidence if e.source == "catalogue:paths:none")
    assert "every path answered alike (HTTP 405)" in ev.note
    out = CliRunner().invoke(cli.main, ["--db", str(lens.store.path), "show", p.id]).output
    assert out.count("every path answered alike (HTTP 405)") == 1
    assert "GET /props (no key): method not allowed (HTTP 405)" in out
    assert out.index("GET /props (no key)") < out.index("every path answered alike")


def test_at2_dict_host_is_not_uniform(lens):
    p, _ = lens.probe(BASE, "m", "openai", no_key=True, transport=Stub("paths-dict"))
    assert not any(r.get("uniform") for r in p.get("deployment.listing_paths"))


# ---------------------------------------------------------------- AT3 L4
def test_at3_shipped_paths_and_plan():
    paths = [p.path for p in sp.load().listing_paths]
    assert paths[7:13] == ["/openai/v1/models", "/v1beta/models", "/api/v0/models", "/model/info", "/info", "/props"]
    assert len(paths) == N and lp.MAX_PATHS == 24 and paths[13:] == ["/api/version", "/api/ps", "/version"]   # v0.56.0
    assert len(lp.applicable(sp.load().listing_paths, BASE, "openai")) == N
    assert lp.applicable(sp.load().listing_paths, BASE + "/v1", "openai") == []
    assert ep.keyless_plan_text(1, N) == f"probe: at least {N + 1} HTTP requests (keyless 1, listing paths (no key) {N})"


# ---------------------------------------------------------------- AT4 L4/L5
def test_at4_new_shapes():
    r = lp.classify(200, {}, {"data": [{"model_name": "a"}, {"model_name": "b"}]}, KEY)
    assert (r.cls, r.id_key, r.ids) == ("listing", "model_name", ["a", "b"])
    r = lp.classify(200, {}, {"models": [{"name": "models/g-1"}], "nextPageToken": "x"}, KEY)
    assert r.cls == "listing (first page)" and r.ids == ["models/g-1"]
    r = lp.classify(200, {}, {"model_id": "m\x1b", "max_input_tokens": 1}, KEY)
    assert (r.cls, r.model, r.ids) == ("server info", "m\\x1b", [])
    r = lp.classify(200, {}, {"model_alias": KEY, "model_path": "/srv/x.gguf"}, KEY)
    assert r.cls == "server info" and KEY not in r.model
    assert lp.classify(200, {}, {"model_id": 3}, KEY).cls == "other"
    assert lp.classify(200, {}, {"model_id": "x" * 201}, KEY).cls == "other"


def test_at4_info_host(lens):
    p, _ = lens.probe(BASE, "m", "openai", no_key=True, transport=Stub("paths-info"))
    rows = {r["path"]: r for r in p.get("deployment.listing_paths")}
    assert rows["/info"]["class"] == "server info" and rows["/info"]["model"] == "stub-tgi-model"
    assert rows["/model/info"]["class"] == "listing" and rows["/v1beta/models"]["class"] == "listing (first page)"
    assert "/srv" not in json.dumps(rows)
    # the first listing (path order) feeds available_models; server info never does
    assert p.get("deployment.available_models") == ["models/stub-gem-1"]
    assert lp.line(rows["/info"]) == "GET /info (no key): server info, serves stub-tgi-model"
