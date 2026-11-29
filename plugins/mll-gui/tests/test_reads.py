# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""O2 + revision m12: reads use only the `gui` command's lens.store read methods behind one lock (DB bytes unchanged
across a session of reads); every value read or relayed (catalogue, endpoints, packs, plan documents, refusals, job
output) reaches the page JSON-encoded with <, >, & as \\u escapes and control characters made visible."""
import hashlib
import json

import pytest

import gfix

EVIL = "<script>alert(1)</script>&amp;&#x3c;\x1b[31m\x07‮"
SHOWN = "<script>alert(1)</script>&amp;&#x3c;\\x1b[31m\\x07\\u202e"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client, lens
    gfix.stop(srv)


def seed_evil(lens, pid="abcdef012345"):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="endpoint", location="https://h.example/v1?" + EVIL, model_hint="m"),
                      [Evidence(field="identity.name", value=EVIL, confidence=0.9, source="user"),
                       Evidence(field="identity.family", value=EVIL, confidence=0.9, source="user"),
                       Evidence(field="deployment.auth", value=EVIL, confidence=0.8, source="keyless:auth")])
    p.id = pid
    return lens.store.save(p)


def no_raw_html(raw: bytes):
    assert b"<" not in raw and b">" not in raw and b"&" not in raw and b"\x1b" not in raw and b"\x07" not in raw


def test_models_read(served):
    app, rec, c, lens = served
    seed_evil(lens)
    st, _, raw = c.get("/api/reads/models")
    assert st == 200
    no_raw_html(raw)
    m = json.loads(raw)["models"][0]
    assert m["id"] == "abcdef012345" and m["name"] == SHOWN and m["family"] == SHOWN
    assert m["location"].startswith("https://h.example:443/v1")       # cleaned: no query
    assert rec.captures == []


def test_failed_endpoints_read_is_an_error_not_a_crash(served):
    app, rec, c, lens = served
    rec.on(lambda a: a[:2] == ["endpoints", "--json"], 1, "", "Error: " + EVIL)
    st, _, raw = c.get("/api/reads/endpoints")
    assert st == 200
    no_raw_html(raw)
    assert json.loads(raw)["endpoints"] == [] and SHOWN in json.loads(raw)["error"]


def test_plan_and_refusal_relayed_escaped(served):
    app, rec, c, lens = served
    seed_evil(lens)
    doc = gfix.plan_doc("drift", model=EVIL, refused={"plugin": "cost", "reason": EVIL})
    doc["notes"] = [EVIL]
    rec.on_plan(doc, code=1, err=EVIL)
    st, _, raw = c.post("/api/plan", {"path": ["drift"], "values": {"pid": "abcdef012345"}})
    no_raw_html(raw)
    d = json.loads(raw)
    assert d["refused"]["reason"] == SHOWN and d["plan"]["notes"] == [SHOWN] and d["stderr"] == SHOWN
    assert d["stored_auth"] == {"abcdef012345": SHOWN}


def test_no_document_error_escaped(served):
    app, rec, c, lens = served
    rec.rules.insert(0, (lambda a: "--plan-only" in a, 2, EVIL, EVIL + "\nline2 " + gfix.KEY))
    st, _, raw = c.post("/api/plan", {"path": ["drift"], "values": {"pid": "abcdef012345"}})
    no_raw_html(raw)
    d = json.loads(raw)
    assert d["stderr"] == SHOWN + "\nline2 ***" and d["stdout"] == SHOWN


def test_key_never_relayed_from_a_plan_document(served):
    app, rec, c, lens = served
    doc = gfix.plan_doc("drift", model=gfix.KEY)
    rec.on_plan(doc)
    st, _, raw = c.post("/api/plan", {"path": ["drift"], "values": {"pid": "abcdef012345"}})
    assert gfix.KEY.encode() not in raw
    assert json.loads(raw)["plan"]["targets"][0]["credentials"]["header"] == "authorization: bearer"


def test_job_output_escaped(served):
    app, rec, c, lens = served
    rec.job_lines = [("out", EVIL), ("err", "key " + gfix.KEY)]
    st, doc = c.jpost("/api/run", {"path": ["list"], "values": {}})
    st, _, raw = c.get(f"/api/jobs/{doc['job']}?since=0")
    no_raw_html(raw)
    lines = json.loads(raw)["lines"]
    assert lines[0]["t"] == SHOWN and lines[1]["t"] == "key ***"


def test_tree_escaped(served):
    app, rec, c, lens = served
    st, _, raw = c.get("/api/tree")
    assert st == 200
    no_raw_html(raw)
    assert any(g["group"] == "Core" for g in json.loads(raw)["groups"])


def test_start_page(served, monkeypatch):
    app, rec, c, lens = served
    st, d = c.jget("/api/start")
    assert st == 200
    assert d["key_set"] is True and "numpy" in d["doctor"]
    assert d["warning"] == (f"single-user machine only: while it runs, any local process that can reach "
                            f"127.0.0.1:{c.port} can use this GUI and the key it was started with; while a chat session is open, "
                            "a process that obtains its id can send prompts with that key until the session ends (0.8.0)")
    app.flows.key_set = False
    assert c.jget("/api/start")[1]["key_set"] is False
    st, _, html = c.get("/")
    assert b"MODELLENS_API_KEY set" in html or b"key-set" in html


def _digest(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_reads_write_nothing(served, tmp_path):
    app, rec, c, lens = served
    seed_evil(lens)
    gfix.seed_keyless(lens, "https://api.example.com/v1", "m", auth="public listing")
    path = lens.store.path
    before = _digest(path)
    for _ in range(3):
        c.get("/api/reads/models")
        app.reads.models()
        app.reads.resolve("abcd", "MODEL_ID")
        app.reads.stored_auth("abcdef012345")
        app.reads.keyless_result("https://api.example.com/v1", "m", "1970-01-01T00:00:00+00:00")
        app.reads.ids()
    assert _digest(path) == before


def test_reads_resolve_prefix(served):
    app, rec, c, lens = served
    seed_evil(lens)
    r = app.reads
    assert r.resolve("abcd", "MODEL_ID") == "abcdef012345"
    assert r.resolve(" ABCD ", "MODEL_ID") == "abcdef012345"         # as the CLI: stripped, lower-cased
    assert r.resolve("abzz", "MODEL_ID") == "abzz"                   # never a prefix query for non-hex
    assert r.resolve("abc", "MODEL_ID") == "abc"                     # nor for fewer than 4 characters
    assert r.resolve("abcdef012345", "MODEL_ID") == "abcdef012345"
    assert r.resolve("https://abcd", "URL|MODEL_ID|PATH") == "https://abcd"
    seed_evil(lens, "abcd00000000")
    assert r.resolve("abcd", "MODEL_ID") == "abcd"                   # ambiguous: passed through, the CLI says so


def test_reads_resolve_path_wins(served, tmp_path, monkeypatch):
    app, rec, c, lens = served
    seed_evil(lens)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "abcd").mkdir()
    assert app.reads.resolve("abcd", "MODEL_ID|PATH") == "abcd"
    assert app.reads.resolve("abcd", "MODEL_ID") == "abcdef012345"
