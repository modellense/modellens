# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""G1, G8 (server part), G10: the workbench's read routes. JSON
shapes with model_id keys; same-site checks as 0.1.0; 12-hex IDs only (400 otherwise, no prefix resolution); every
read under `reads.lock`; nothing written (DB bytes and the home listing unchanged after 100 mixed reads); the gate and
modify-status routes degrade without mll-modify 0.1.5's accessor instead of raising."""
from __future__ import annotations

import hashlib
import json
import threading

import pytest

import gfix


def _ev(field, value, source="user", conf=0.9):
    from modellens.plugin_api import Evidence
    return Evidence(field=field, value=value, confidence=conf, source=source)


def save(lens, pid, kind="file", location=None, ev=(), model=None):
    from modellens.plugin_api import Target
    from modellens.refine import build_profile
    t = Target(kind=kind, location=location or (f"/models/{pid}" if kind == "file" else "http://127.0.0.1:9/v1"),
               model_hint=model or (pid if kind == "endpoint" else None), api_style="openai" if kind == "endpoint"
               else None)
    p = build_profile(t, list(ev))
    p.id = pid
    return lens.store.save(p)


A, B, C, E = "aaaaaaaaaaa1", "bbbbbbbbbbb2", "ccccccccccc3", "eeeeeeeeeee4"


@pytest.fixture
def world(lens):
    save(lens, A, ev=[_ev("identity.family", "qwen2", "config:a"), _ev("identity.name", "Qwen-A"),
                      _ev("identity.family", "llama", "gguf:b", 0.4)])
    save(lens, B, ev=[_ev("identity.name", "B"), _ev("lineage.parent", A, "modellens:quantize", 1.0)])
    save(lens, C, ev=[_ev("identity.name", "C"), _ev("lineage.parent", "0123456789ab", "modellens:x", 1.0)])
    save(lens, E, kind="endpoint", ev=[_ev("identity.name", "m"), _ev("deployment.auth", "required (bearer)",
                                                                     "keyless:auth", 0.8)])
    save(lens, E, kind="endpoint", ev=[_ev("identity.name", "m2"), _ev("deployment.auth", "required (bearer)",
                                                                      "keyless:auth", 0.8)])
    run = {"suite": "arith-smoke", "suite_sha256": "0" * 64, "settings": {"max_tokens": 5},
           "metrics": {"accuracy": 0.5}, "samples": [{"id": f"q{i}", "correct": i % 2 == 0} for i in range(700)]}
    ev = lens.store.save_eval(A, run, [])
    job = lens.store.create_job(A, "quantize", {"backend": "int8"}, "planned", {"plan": {"backend": "int8"}})
    lens.store.update_job(job["id"], status="done", message="finished")
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield {"app": app, "c": client, "lens": lens, "eval": ev["id"], "job": job["id"], "rec": rec}
    gfix.stop(srv)


ROUTES = ["/api/catalogue", f"/api/model/{A}", f"/api/model/{A}/evidence", f"/api/model/{E}/history",
          f"/api/model/{A}/evals", f"/api/model/{A}/jobs", f"/api/model/{B}/gates", f"/api/model/{E}/modifiers",
          "/api/modify/status",
          f"/api/resolve?prefix=aaaa"]


def test_catalogue_shape_and_lineage(world):
    st, d = world["c"].jget("/api/catalogue")
    assert st == 200 and isinstance(d["version"], str)
    rows = {m["model_id"]: m for m in d["models"]}
    assert set(rows) == {A, B, C, E}
    assert set(rows[A]) == {"model_id", "kind", "family", "name", "location", "updated_at", "parent_model_id",
                            "parent_field", "parent_missing", "created_at"}     # 0.32.0: created_at (the date sort)
    assert rows[B]["parent_model_id"] == A and rows[B]["parent_field"] == "lineage.parent" and not rows[B]["parent_missing"]
    assert rows[C]["parent_model_id"] == "0123456789ab" and rows[C]["parent_missing"] is True
    assert rows[A]["parent_model_id"] is None


def test_model_view(world):
    st, d = world["c"].jget(f"/api/model/{A}")
    assert st == 200 and d["model_id"] == A and d["kind"] == "file" and d["updated_at"]
    f = {x["field"]: x for x in d["fields"]}
    assert f["identity.family"]["value"] == "qwen2" and 0 < f["identity.family"]["confidence"] <= 1
    assert f["identity.family"]["conflicts"] and f["identity.family"]["conflicts"][0]["value"] == "llama"
    assert d["lineage"]["children"] == [{"model_id": B, "field": "lineage.parent", "modifier": None,
                                          "created_at": world["lens"].store.get(B).created_at}]   # 0.56.0: modifier
    st, d = world["c"].jget(f"/api/model/{B}")
    assert d["lineage"]["parent_model_id"] == A and d["lineage"]["parent_missing"] is False
    st, d = world["c"].jget(f"/api/model/{E}")
    assert d["flags"]["deployment.auth"] == "required (bearer)"


def test_unknown_and_malformed_ids(world):
    st, d = world["c"].jget("/api/model/0123456789ab")
    assert st == 404 and d["error"] == "not in this catalogue"
    for bad in ("AAAAAAAAAAA1", "aaaa", "aaaaaaaaaaa", "aaaaaaaaaaa12", "..%2f..%2fetc", "aaaaaaaaaaa%31", "zzzzzzzzzzzz"):
        st, _ = world["c"].jget(f"/api/model/{bad}")
        assert st == 400, bad
        st, _ = world["c"].jget(f"/api/model/{bad}/evidence")
        assert st == 400, bad
    for path in ("/api/evals/XYZ", "/api/modjobs/12", f"/api/evals/{'0' * 13}"):
        st, _ = world["c"].jget(path)
        assert st == 400, path


def test_evidence_paged(world):
    st, d = world["c"].jget(f"/api/model/{A}/evidence?offset=1&limit=1")
    assert st == 200 and d["total"] == 3 and d["offset"] == 1 and len(d["rows"]) == 1
    assert set(d["rows"][0]) == {"field", "value", "source", "method", "confidence", "note"}
    st, _ = world["c"].jget(f"/api/model/{A}/evidence?limit=501")
    assert st == 400
    st, _ = world["c"].jget(f"/api/model/{A}/evidence?offset=-1")
    assert st == 400


def test_history_points_and_changes(world):
    st, d = world["c"].jget(f"/api/model/{E}/history")
    assert st == 200 and len(d["points"]) == 2
    a, b = d["points"][0]["ts"], d["points"][1]["ts"]
    from urllib.parse import quote
    st, d = world["c"].jget(f"/api/model/{E}/history?a={quote(a)}&b={quote(b)}")
    assert st == 200 and {"field": "identity.name", "a": "m", "b": "m2"} in d["changes"]
    st, _ = world["c"].jget(f"/api/model/{E}/history?a=nope&b={quote(b)}")
    assert st == 404


def test_evals_and_eval_samples_paged(world):
    st, d = world["c"].jget(f"/api/model/{A}/evals")
    assert st == 200 and d["evals"][0]["eval_id"] == world["eval"] and d["evals"][0]["model_id"] == A
    assert "samples" not in d["evals"][0] and "profile_id" not in d["evals"][0]
    st, d = world["c"].jget(f"/api/evals/{world['eval']}?offset=100&limit=500")
    assert st == 200 and d["samples_total"] == 700 and len(d["samples"]) == 500 and d["samples"][0]["id"] == "q100"
    st, _ = world["c"].jget("/api/evals/0123456789ab")
    assert st == 404


def test_jobs_and_job_log(world):
    st, d = world["c"].jget(f"/api/model/{A}/jobs")
    assert st == 200 and d["jobs"][0]["job_id"] == world["job"] and d["jobs"][0]["model_id"] == A
    st, d = world["c"].jget(f"/api/modjobs/{world['job']}")
    assert st == 200 and d["job_id"] == world["job"] and isinstance(d["log"], list) and "log_total" in d
    st, _ = world["c"].jget("/api/modjobs/0123456789ab")
    assert st == 404


def test_job_log_is_scrubbed(world):
    lens = world["lens"]
    j = lens.store.create_job(A, "quantize", {}, "running", {})
    lens.store.update_job(j["id"], log_line=f"key {gfix.KEY} here")
    lens.store.update_job(j["id"], log_line="<b>x</b>\x1b[1m")
    st, _, raw = world["c"].get(f"/api/modjobs/{j['id']}")
    assert st == 200 and gfix.KEY.encode() not in raw and b"<b>" not in raw and b"\x1b" not in raw


class _Ext014:
    """An mll-modify 0.1.4 extension: no read_api."""

    def modifiers_for(self, pid):
        return []


class _ExtBroken:
    def read_api(self):
        raise RuntimeError("boom")


def test_resolve(world):
    c = world["c"]
    assert c.jget("/api/resolve?prefix=aaaa") == (200, {"model_id": A})
    save(world["lens"], "aaaab0000000")
    assert c.jget("/api/resolve?prefix=aaaa") == (200, {"ambiguous": 2})
    assert c.jget("/api/resolve?prefix=ffff")[0] == 404
    for bad in ("aaa", "AAAA", "aaaaaaaaaaaa", "aa%25", ""):
        assert c.jget(f"/api/resolve?prefix={bad}")[0] == 400, bad


@pytest.mark.parametrize("path", ROUTES)
def test_same_site_checks(world, path):
    c = world["c"]
    host = c.host
    assert c.get(path)[0] == 200
    assert c.get(path, {"Origin": "http://evil.example"})[0] == 403
    assert c.get(path, {"Origin": "null"})[0] == 403
    assert c.get(path, {"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert c.get(path, {"Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin"})[0] == 200
    assert c.get(path, {"Host": "evil.example"})[0] == 403


class CountingLock:
    def __init__(self):
        self._l = threading.Lock()
        self.n = 0

    def __enter__(self):
        self._l.acquire()
        self.n += 1
        return self

    def __exit__(self, *a):
        self._l.release()

    def acquire(self, *a, **k):
        r = self._l.acquire(*a, **k)
        if r:
            self.n += 1
        return r

    def release(self):
        self._l.release()


@pytest.mark.parametrize("path", ROUTES[:-2] + [f"/api/evals/X", f"/api/modjobs/X"])
def test_every_read_holds_the_lock(world, path):
    path = path.replace("/api/evals/X", f"/api/evals/{world['eval']}").replace("/api/modjobs/X",
                                                                               f"/api/modjobs/{world['job']}")
    lock = CountingLock()
    world["app"].reads.lock = lock
    world["app"].lock = lock
    assert world["c"].get(path)[0] == 200
    assert lock.n >= 1, path


def test_100_mixed_reads_write_nothing(world, tmp_path):
    db = world["lens"].store.path

    def state():
        home = sorted(str(p.relative_to(tmp_path)) for p in (tmp_path / "home").rglob("*")) \
            if (tmp_path / "home").exists() else []
        return hashlib.sha256(open(db, "rb").read()).hexdigest(), home
    world["c"].get("/api/catalogue")
    before = state()
    paths = ROUTES + [f"/api/evals/{world['eval']}", f"/api/modjobs/{world['job']}", "/api/model/0123456789ab"]
    for i in range(100):
        world["c"].get(paths[i % len(paths)])
    assert state() == before
    assert world["rec"].captures == [] and world["rec"].started == []


def test_lineage_map_cached_per_updated_at(world, monkeypatch):
    app = world["app"]
    calls = []
    real = app.reads.store.get

    def counting(pid):
        calls.append(pid)
        return real(pid)
    monkeypatch.setattr(app.reads.store, "get", counting)
    world["c"].get("/api/catalogue")
    first = len(calls)
    world["c"].get("/api/catalogue")
    assert len(calls) == first                      # unchanged catalogue: nothing parsed again
    save(world["lens"], C, ev=[_ev("identity.name", "C2")])
    world["c"].get("/api/catalogue")
    assert calls[first:] == [C]                     # only the changed row


def test_lineage_cycle_and_deep_chain_are_served_flat(lens):
    ids = [f"{i:012x}" for i in range(1, 1001)]
    for i, pid in enumerate(ids):
        ev = [_ev("lineage.parent", ids[i - 1], "modellens:x", 1.0)] if i else []
        save(lens, pid, ev=ev)
    save(lens, "fffffffffff1", ev=[_ev("lineage.parent", "fffffffffff2", "modellens:x", 1.0)])
    save(lens, "fffffffffff2", ev=[_ev("lineage.parent", "fffffffffff1", "modellens:x", 1.0)])
    app, srv, c = gfix.serve(lens, gfix.Recorder())
    try:
        st, d = c.jget("/api/catalogue")
        assert st == 200 and len(d["models"]) == 1002
        rows = {m["model_id"]: m for m in d["models"]}
        assert rows["fffffffffff1"]["parent_model_id"] == "fffffffffff2"
        assert rows[ids[-1]]["parent_model_id"] == ids[-2]
    finally:
        gfix.stop(srv)


def test_reads_escape_for_the_page(world):
    save(world["lens"], "ddddddddddd5", ev=[_ev("identity.name", "<img src=x onerror=alert(1)>‮&")])
    for path in ("/api/catalogue", "/api/model/ddddddddddd5", "/api/model/ddddddddddd5/evidence"):
        st, _, raw = world["c"].get(path)
        assert st == 200 and b"<" not in raw and b">" not in raw and b"&" not in raw, path
        assert "‮".encode() not in raw
    st, d = world["c"].jget("/api/model/ddddddddddd5")
    assert {x["field"]: x for x in d["fields"]}["identity.name"]["value"].endswith("\\u202e&")
    json.dumps(d)
