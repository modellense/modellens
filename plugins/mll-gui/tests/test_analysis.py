# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""G2: the analysis slot. One analysis subprocess at a
time next to the run slot (429 with what is running); started only by POST from fixed argv templates on stored IDs;
stdout to a private file capped at DOC_MAX (refused above it); timeout kills the process group; parsed once and cached
by (kind, argv, updated_at) within 16 entries and a byte budget; `refresh` re-runs; a changed profile invalidates;
large lists served in pages. Real subprocesses (tests/fake_mll.py), waits on a Condition or a FIFO, never a sleep."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path

import pytest

import gfix

FAKE = str(Path(__file__).with_name("fake_mll.py"))
A, B, E = "aaaaaaaaaaa1", "bbbbbbbbbbb2", "eeeeeeeeeee4"


def _ev(field, value, source="user", conf=0.9):
    from modellens.plugin_api import Evidence
    return Evidence(field=field, value=value, confidence=conf, source=source)


def save(lens, pid, kind="file", ev=()):
    from modellens.plugin_api import Target
    from modellens.refine import build_profile
    t = Target(kind=kind, location=f"/models/{pid}" if kind == "file" else "http://127.0.0.1:9/v1",
               model_hint=pid if kind == "endpoint" else None, api_style="openai" if kind == "endpoint" else None)
    p = build_profile(t, list(ev))
    p.id = pid
    return lens.store.save(p)


@pytest.fixture
def slot(lens, tmp_path):
    save(lens, A, ev=[_ev("identity.name", "A")])
    save(lens, B, ev=[_ev("identity.name", "B"), _ev("lineage.parent", A, "modellens:x", 1.0)])
    save(lens, E, kind="endpoint", ev=[_ev("identity.name", "m")])
    ctl, log = tmp_path / "ctl.json", tmp_path / "log.jsonl"
    log.write_text("")
    ctl.write_text(json.dumps({"mode": "doc", "n": 3}))
    rec = gfix.Recorder()
    rec.env.update({"FAKE_CTL": str(ctl), "FAKE_LOG": str(log)})
    app, srv, client = gfix.serve(lens, rec)
    app.analysis.prefix = [sys.executable, FAKE]
    app.analysis.env = dict(rec.env)
    yield {"app": app, "c": client, "ctl": ctl, "log": log, "lens": lens, "tmp": tmp_path, "rec": rec}
    app.analysis.stop_all()
    gfix.stop(srv)


def launches(s):
    return [json.loads(x) for x in s["log"].read_text().splitlines() if x]


def start(s, kind="inspect", model_id=A, **kw):
    return s["c"].jpost("/api/analysis", {"kind": kind, "model_id": model_id, **kw})


def result(s, kind="inspect", model_id=A, q="wait=25"):
    return s["c"].jget(f"/api/model/{model_id}/analysis/{kind}?{q}")


def test_argv_templates_and_result(slot):
    st, d = start(slot, options={"no_spectral": True, "top": 5, "all": True})
    assert st == 200 and d["state"] in ("running", "done")
    st, d = result(slot)
    assert st == 200 and d["state"] == "done" and d["summary"]["totals"] == {"tensors": 3}
    assert launches(slot)[-1] == ["inspect", "--json", "--no-spectral", "--top=5", "--all", "--", A]
    assert d["as_of"] and d["cmdline"].startswith("mll inspect")
    for kind, mid, extra, want in (("diff-parent", B, {}, ["diff", "--parent", "--json", "--", B]),
                                   ("diff", A, {"other_model_id": B}, ["diff", "--json", "--", A, B]),
                                   ("drift-history", E, {"options": {"limit": 7}},
                                    ["drift", "--history", "--json", "--limit=7", "--", E])):
        st, _ = start(slot, kind, mid, **extra)
        assert st == 200, kind
        q = "wait=25" + (f"&other_model_id={B}" if "other_model_id" in extra else "")
        assert result(slot, kind, mid, q)[1]["state"] == "done"
        assert launches(slot)[-1] == want


@pytest.mark.parametrize("body,status", [
    ({"kind": "rm", "model_id": A}, 400), ({"kind": "inspect", "model_id": "AAAA"}, 400),
    ({"kind": "inspect", "model_id": "0123456789ab"}, 404), ({"kind": "inspect", "model_id": E}, 409),
    ({"kind": "drift-history", "model_id": A}, 409), ({"kind": "diff", "model_id": A}, 400),
    ({"kind": "diff", "model_id": A, "other_model_id": A}, 400),
    ({"kind": "inspect", "model_id": A, "options": {"top": "5; rm -rf /"}}, 400),
    ({"kind": "inspect", "model_id": A, "options": {"top": 0}}, 400),
    ({"kind": "inspect", "model_id": A, "options": {"evil": 1}}, 400),
    ({"kind": "inspect", "model_id": A, "argv": ["--x"]}, 400),
])
def test_refusals_before_any_process(slot, body, status):
    st, d = slot["c"].jpost("/api/analysis", body)
    assert st == status, d
    assert launches(slot) == []


def test_get_never_starts_a_process(slot):
    st, d = result(slot, q="wait=0")
    assert st == 200 and d["state"] == "none"
    assert launches(slot) == []
    assert slot["c"].get(f"/api/model/{A}/analysis/inspect", {"Origin": "http://evil.example"})[0] == 403
    assert slot["c"].post("/api/analysis", {"kind": "inspect", "model_id": A}, {"Origin": "http://evil"})[0] == 403


def _blocking(slot):
    fifo = slot["tmp"] / "fifo"
    os.mkfifo(fifo)
    slot["ctl"].write_text(json.dumps({"mode": "block", "fifo": str(fifo), "n": 3}))
    return fifo


def _release(fifo):
    with open(fifo, "w") as f:
        f.write("go")


def test_one_at_a_time(slot):
    fifo = _blocking(slot)
    st, d = start(slot)
    assert st == 200 and d["state"] == "running"
    st, d = start(slot, "diff-parent", B)
    assert st == 429 and d["busy"] == f"inspect for {A}"
    st, d = result(slot, q="wait=0")
    assert d["state"] == "running"
    _release(fifo)
    assert result(slot)[1]["state"] == "done"
    slot["ctl"].write_text(json.dumps({"mode": "doc", "n": 3}))
    assert start(slot, "diff-parent", B)[0] == 200


def test_a_running_job_does_not_block_analysis(slot):
    slot["rec"].hold = True
    st, d = slot["c"].jpost("/api/run", {"path": ["list"], "values": {}})
    assert st == 200 and slot["app"].runner.busy()
    assert start(slot)[0] == 200 and result(slot)[1]["state"] == "done"
    slot["rec"].release()


def test_cache_hit_refresh_and_invalidation(slot):
    start(slot)
    assert result(slot)[1]["state"] == "done"
    assert len(launches(slot)) == 1
    st, d = start(slot)
    assert st == 200 and d["state"] == "done" and d["cached"] is True and len(launches(slot)) == 1
    st, d = start(slot, refresh=True)
    assert result(slot)[1]["state"] == "done" and len(launches(slot)) == 2
    save(slot["lens"], A, ev=[_ev("identity.name", "A2")])                  # updated_at changes
    st, d = result(slot, q="wait=0")
    assert d["state"] == "stale"
    st, d = start(slot)
    assert d.get("cached") is not True and result(slot)[1]["state"] == "done" and len(launches(slot)) == 3
    start(slot, options={"top": 3})                                          # other argv: another run
    assert result(slot)[1]["state"] == "done" and len(launches(slot)) == 4


def test_cache_limits(slot):
    an = slot["app"].analysis
    an.cache_entries = 2
    for top in (1, 2, 3):
        start(slot, options={"top": top})
        assert result(slot)[1]["state"] == "done"
    assert len(an.cache) <= 2
    an.cache_bytes = 10
    start(slot, options={"top": 9})
    assert result(slot)[1]["state"] == "done"            # the newest is kept (served), older ones evicted
    assert len(an.cache) == 1


def test_doc_cap_refuses(slot):
    slot["app"].analysis.doc_max = 1000
    slot["ctl"].write_text(json.dumps({"mode": "big", "n": 5000}))
    start(slot)
    st, d = result(slot)
    assert d["state"] == "error" and "larger than" in d["error"]
    assert not list(Path(slot["app"].analysis.tmpdir).iterdir())          # the private file is gone


@pytest.mark.quiet
def test_timeout_kills_the_group(slot):
    slot["app"].analysis.timeout = 0.5
    slot["app"].analysis.delays = (0.2, 0.2)
    _blocking(slot)
    start(slot)
    st, d = result(slot)
    assert d["state"] == "error" and "timed out" in d["error"]
    assert not slot["app"].analysis.running()


def test_failure_and_unreadable_document(slot):
    slot["ctl"].write_text(json.dumps({"mode": "fail"}))
    start(slot)
    d = result(slot)[1]
    assert d["state"] == "error" and "exit 1" in d["error"] and "no such model" in d["stderr"]
    slot["ctl"].write_text(json.dumps({"mode": "raw", "text": "not json"}))
    start(slot, refresh=True)
    d = result(slot)[1]
    assert d["state"] == "error" and "could not be read" in d["error"]


def test_document_scrubbed_with_the_key(slot):
    start(slot)
    st, _, raw = slot["c"].get(f"/api/model/{A}/analysis/inspect?wait=25")
    assert gfix.KEY.encode() not in raw


def test_private_file_mode_and_cleanup(slot):
    an = slot["app"].analysis
    assert oct(os.stat(an.tmpdir).st_mode & 0o777) == "0o700"
    start(slot)
    result(slot)
    assert list(Path(an.tmpdir).iterdir()) == []


def test_paging_a_10000_tensor_report(slot):
    slot["ctl"].write_text(json.dumps({"mode": "doc", "n": 10000}))
    start(slot)
    st, d = result(slot, q="wait=25&list=tensors&offset=2000&limit=1000&sort=name")
    assert st == 200 and d["page"]["total"] == 10000 and len(d["page"]["items"]) == 1000
    assert d["page"]["offset"] == 2000 and d["summary"]["tensors"] == {"list": "tensors", "total": 10000}
    names = [x["name"] for x in d["page"]["items"]]
    assert names == sorted(names)
    st, d = result(slot, q="list=tensors&limit=1000&sort=-numel")
    assert d["page"]["items"][0]["numel"] == 10000
    for bad in ("list=tensors&limit=1001", "list=tensors&sort=__class__", "list=nope", "list=tensors&offset=-1"):
        assert result(slot, q=bad)[0] == 400, bad


def test_a_sorted_page_puts_missing_values_last_both_ways():
    from mll_gui.analysis import page
    doc = {"tensors": [{"name": "a", "spectral_norm": None}, {"name": "b", "spectral_norm": 2.5}, {"name": "c", "spectral_norm": 7}, {"name": "d"}]}
    names = lambda sort: [x["name"] for x in page(doc, "tensors", None, None, sort)["items"]]      # noqa: E731
    assert names("spectral_norm") == ["b", "c", "a", "d"] and names("-spectral_norm") == ["c", "b", "a", "d"]


def test_stop_all_on_exit(slot):
    _blocking(slot)
    start(slot)
    an = slot["app"].analysis
    done = threading.Event()
    threading.Thread(target=lambda: (an.stop_all(), done.set()), daemon=True).start()
    assert done.wait(30) and not an.running()
