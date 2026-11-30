# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.17.0 (plan; review): the
server side. AT2 the form fields the widgets need (switch/slider/browse, probe's list-mode bounds), AT3 `/api/fs`, AT4
browse → scan, AT5 `/api/endpoint-host?url=` and the URL box's lookup, AT6 catalogue duplicates and their dry run, AT7
the static rules for the new scripts. The page side (AT1, AT2, AT5, AT6 views) is in tests/js/v0170.test.js."""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote

import pytest

import gfix
from test_static import FORBIDDEN

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
REFUSED = "not a folder this browser lists"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def home() -> Path:
    h = Path(os.environ["MODELLENS_HOME"])
    h.mkdir(parents=True, exist_ok=True)
    return h


def fs(c, path=None, hidden=False, headers=None):
    q = []
    if path is not None:
        q.append("path=" + quote(str(path), safe=""))
    if hidden:
        q.append("hidden=1")
    return c.jget("/api/fs" + ("?" + "&".join(q) if q else ""), headers)


def tree(tmp_path) -> Path:
    t = tmp_path / "models"
    (t / "b-folder").mkdir(parents=True)
    (t / "A-folder").mkdir()
    (t / "z.safetensors").write_bytes(b"x" * 10)
    (t / "a.bin").write_bytes(b"y" * 3)
    (t / ".hidden").write_text("h")
    return t


def other_case(p: Path) -> str | None:
    """The same path in other letter case, when this file system says it is the same folder (APFS default)."""
    v = str(p).swapcase()
    try:
        return v if os.path.samefile(v, p) else None
    except OSError:
        return None


# ---------------------------------------------------------------- AT2 (server part): the fields the widgets use
def test_at2_fields_for_widgets():
    from mll_gui import introspect
    from modellens.plugin_api import command_tree
    forms = introspect.forms(command_tree())
    cmds = {c["label"]: c for g in forms for c in g["commands"]}
    scan = {f["name"]: f for f in cmds["scan"]["fields"]}
    assert scan["path"]["browse"] is True
    assert {f["name"]: f for f in cmds["inspect"]["fields"]}["target"]["browse"] is True        # MODEL_ID|PATH
    assert {f["name"]: f for f in cmds["drift"]["fields"]}["pid"]["browse"] is False
    probe = cmds["probe"]
    assert probe["fields"] and {f["name"]: f for f in probe["fields"]}["no_key"]["widget"] == "checkbox"   # rendered as a switch
    lm = {f["name"]: f for f in probe["list_mode"]}
    assert (lm["parallel"]["min"], lm["parallel"]["max"], lm["parallel"]["kind"]) == (1, 32, "int")
    assert lm["host_interval"]["kind"] == "float" and lm["host_interval"]["min"] == 0
    assert not {"parallel", "host_interval"} & {f["name"] for f in probe["fields"]}       # still refused as form values
    drift = {f["name"]: f for f in cmds["drift"]["fields"]}
    assert drift["host_interval"]["kind"] == "float" and drift["parallel"]["max"] == 32
    assert "list_mode" not in cmds["drift"]


# ---------------------------------------------------------------- AT3 /api/fs
def test_at3_lists_a_folder_folders_first_sizes_no_dot_entries(served, tmp_path):
    app, rec, c = served
    t = tree(tmp_path)
    st, d = fs(c, t)
    assert st == 200 and d["path"] == os.path.realpath(t)
    names = [(e["name"], e["kind"]) for e in d["entries"]]
    assert names == [("A-folder", "folder"), ("b-folder", "folder"), ("a.bin", "file"), ("z.safetensors", "file")]
    by = {e["name"]: e for e in d["entries"]}
    assert by["z.safetensors"]["size"] == 10 and by["A-folder"]["size"] is None
    assert by["a.bin"]["choose"] and by["A-folder"]["enter"] and by["A-folder"]["choose"]
    assert by["a.bin"]["path"] == os.path.join(os.path.realpath(t), "a.bin")
    assert d["more"] == 0 and d["cut"] is False and d["parent"] == os.path.realpath(t.parent)
    st, d = fs(c, t, hidden=True)
    assert ".hidden" in [e["name"] for e in d["entries"]]
    assert rec.started == [] and rec.captures == []                 # in process: no subprocess


def test_at3_start_is_the_home_folder(served):
    app, rec, c = served
    st, d = fs(c)
    assert st == 200 and d["path"] == os.path.realpath(os.path.expanduser("~"))


def test_at3_refusals_one_wording(served, tmp_path):
    app, rec, c = served
    t = tree(tmp_path)
    h = home()
    (h / "chat").mkdir(exist_ok=True)
    link = tmp_path / "into-home"
    link.symlink_to(h)
    bad = ["relative/path", "~", "~/x", "~root", str(t / "a.bin"), str(t / "missing"), str(h), str(h / "chat"), str(link),
           str(t) + "\x00x", str(t) + "\nx"]
    oc = other_case(h)
    if oc:
        bad.append(oc)                                                # review M2: identity, not strings
    for p in bad:
        st, d = fs(c, p)
        assert st == 400 and d == {"error": REFUSED}, p
    st, d = c.jget("/api/fs?path=%2Ftmp&path=%2Fvar")
    assert st == 400


def test_at3_scan_outside_refuses_other_case_and_links(tmp_path):
    from mll_gui import paths
    h = home()
    (h / "x").mkdir(exist_ok=True)
    oc = other_case(h / "x")
    for p in [oc] if oc else []:
        with pytest.raises(paths.PathRefused, match="inside mll's home"):
            paths.check(p, folder_ok=True, outside=str(h))
    assert paths.inside(str(h / "x"), str(h)) and not paths.inside(str(tmp_path), str(h))
    if oc:
        assert paths.inside(oc, str(h))


def test_at3_db_and_home_greyed_names_scrubbed(served, lens, tmp_path):
    app, rec, c = served
    db = Path(str(lens.store.path))
    other = tmp_path / "copies"
    other.mkdir()
    os.link(db, other / "CAT-COPY.DB")                                # the open DB by identity under another name
    (other / gfix.KEY).write_text("not read")                         # a key-shaped name: shown masked, never choosable
    (other / "plain.gguf").write_text("w")
    st, d = fs(c, other)
    by = {e["name"]: e for e in d["entries"]}
    assert by["CAT-COPY.DB"]["choose"] is False and by["CAT-COPY.DB"]["note"] == "the open catalogue"
    assert gfix.KEY not in str(d)
    masked = [e for e in d["entries"] if e["name"] not in ("CAT-COPY.DB", "plain.gguf")]
    assert len(masked) == 1 and masked[0]["choose"] is False and masked[0]["path"] is None
    assert by["plain.gguf"]["choose"] is True
    h = home()
    st, d = fs(c, h.parent, hidden=True)
    e = next(e for e in d["entries"] if e["name"] == h.name)
    assert e["enter"] is False and e["choose"] is False and e["path"] is None and e["note"] == "mll's home folder"


def test_at3_link_entries_resolved(served, tmp_path):
    app, rec, c = served
    t = tree(tmp_path)
    (t / "to-folder").symlink_to(t / "A-folder")
    (t / "to-file").symlink_to(t / "a.bin")
    (t / "to-home").symlink_to(home())
    st, d = fs(c, t)
    by = {e["name"]: e for e in d["entries"]}
    assert by["to-folder"]["kind"] == "link" and by["to-folder"]["path"] == os.path.realpath(t / "A-folder") and by["to-folder"]["enter"]
    assert by["to-file"]["path"] == os.path.realpath(t / "a.bin") and by["to-file"]["choose"] and not by["to-file"]["enter"]
    assert by["to-home"]["path"] is None and not by["to-home"]["choose"]


@pytest.mark.quiet
def test_at3_stalled_listing_answers_in_time_and_holds_the_slot(served, tmp_path):
    app, rec, c = served
    t = tree(tmp_path)
    gate = threading.Event()
    real = os.scandir

    def slow(p):
        gate.wait(10)
        return real(p)
    app.fs.scandir, app.fs.deadline = slow, 0.5
    t0 = time.monotonic()
    st, d = fs(c, t)
    assert st == 504 and "did not answer" in d["error"] and time.monotonic() - t0 < 3
    st, d = fs(c, t)                                                   # n1: the stalled worker still holds the slot
    assert st == 429 and "still running" in d["error"]
    gate.set()
    assert app.fs.slot.acquire(timeout=5)                              # the worker ends at once once the gate opens
    app.fs.slot.release()
    app.fs.scandir = real
    st, d = fs(c, t)
    assert st == 200


def test_at3_caps(served, tmp_path, monkeypatch):
    from mll_gui import fsbrowse
    app, rec, c = served
    t = tmp_path / "many"
    t.mkdir()
    for i in range(30):
        (t / f"f{i:02d}").write_text("")
    monkeypatch.setattr(fsbrowse, "SHOW_MAX", 5)
    st, d = fs(c, t)
    assert d["shown"] == 5 and d["more"] == 25 and d["cut"] is False
    monkeypatch.setattr(fsbrowse, "SCAN_MAX", 12)
    st, d = fs(c, t)
    assert d["cut"] is True and d["scanned"] == 12 and d["shown"] + d["more"] == 12


def test_at3_cap_constants():
    from mll_gui import fsbrowse
    assert (fsbrowse.DEADLINE, fsbrowse.SHOW_MAX, fsbrowse.SCAN_MAX) == (3.0, 2000, 20_000)


def test_at3_same_site(served, tmp_path):
    app, rec, c = served
    st, _ = fs(c, tmp_path, headers={"Origin": "http://evil.example"})
    assert st == 403
    st, _ = fs(c, tmp_path, headers={"Sec-Fetch-Site": "cross-site"})
    assert st == 403
    st, _, _ = c.post("/api/fs", {})
    assert st in (404, 405)


# ---------------------------------------------------------------- AT4 browse → scan
def test_at4_browsed_file_and_folder_scan(served, tmp_path):
    app, rec, c = served
    t = tree(tmp_path)
    (t / "to-file").symlink_to(t / "a.bin")
    st, d = fs(c, t)
    by = {e["name"]: e for e in d["entries"]}
    for name in ("a.bin", "A-folder", "to-file"):
        st, r = c.jpost("/api/run", {"path": ["scan"], "values": {"path": by[name]["path"]}})
        assert st == 200, (name, r)
        assert rec.started[-1][0] == "scan" and by[name]["path"] in rec.started[-1]


# ---------------------------------------------------------------- AT5 /api/endpoint-host?url= and the URL box
def _write_host():
    from test_v0150 import write_host
    write_host()


def test_at5_url_read_and_refusals(served):
    app, rec, c = served
    home()
    _write_host()
    st, d = c.jget("/api/endpoint-host?url=" + quote("https://api.example.com/v1", safe=""))
    assert st == 200 and d["available"] is True and d["url"] == "https://api.example.com/v1"
    assert d["doc"]["host"] == "api.example.com"
    st, d = c.jget("/api/endpoint-host?url=" + quote("https://unknown.example.org/v1", safe=""))
    assert st == 404
    bad = ["https://u:p@api.example.com/v1", "https://api.example.com/v1?key=abc", "https://api.example.com/v1#x",
           "https://api.example.com/" + gfix.KEY, "https://api.example.com/" + "a" * 2050, "ftp://api.example.com/",
           "https://api.example.com/v1\r\nX: y", "api.example.com"]
    for u in bad:
        st, d = c.jget("/api/endpoint-host?url=" + quote(u, safe=""))
        assert st == 400 and d["error"].startswith("url: not a URL"), u
        assert gfix.KEY not in str(d) and "u:p" not in str(d) and "key=abc" not in str(d)
    for u in ("http://127.0.0.1:11434/v1", "http://localhost:8080/v1", "http://10.0.0.5/v1"):
        st, d = c.jget("/api/endpoint-host?url=" + quote(u, safe=""))
        assert st == 200 and d == {"available": False, "reason": "local server", "url": d["url"]}, u
    st, d = c.jget("/api/endpoint-host?name=exapi&url=" + quote("https://api.example.com/v1", safe=""))
    assert st == 400


def test_at5_url_box_runs_endpoints_lookup(served):
    app, rec, c = served
    st, r = c.jpost("/api/run", {"path": ["endpoints", "lookup"], "values": {"targets": ["https://api.example.com/v1"]}})
    assert st == 200 and rec.started[-1][:2] == ["endpoints", "lookup"] and "https://api.example.com/v1" in rec.started[-1]
    n = len(rec.started)
    st, r = c.jpost("/api/run", {"path": ["endpoints", "lookup"], "values": {"targets": ["https://u:p@api.example.com/v1"]}})
    assert st == 400 and "user info" in r["error"] and len(rec.started) == n


# ---------------------------------------------------------------- AT6 duplicates
def seed(lens, pid, kind, location, hint=None, created="2026-11-01T00:00:00+00:00", parent=None):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    t = Target(kind=kind, location=location, model_hint=hint, api_style="openai" if kind == "endpoint" else None)
    ev = [Evidence(field="identity.family", value="llama", confidence=0.5, source="probe:x")]
    if parent:
        ev.append(Evidence(field="lineage.parent", value=parent, confidence=1.0, source="probe:x"))
    p = build_profile(t, ev)
    p.id, p.created_at = pid, created
    return lens.store.save(p)


def test_at6_sets_kept_newest_variants(served, lens):
    from mll_gui.reads import norm_url
    app, rec, c = served
    assert norm_url("HTTPS://Host:443/v1/") == norm_url("https://host/v1") == "https://host/v1"
    assert norm_url("http://h:443/v1") != norm_url("https://h/v1") and norm_url("https://h/V1") != norm_url("https://h/v1")
    assert norm_url("https://Bücher.example/v1") == "https://xn--bcher-kva.example/v1"
    seed(lens, "aaaaaaaaaaa1", "endpoint", "HTTPS://Host:443/v1/", "m", "2026-11-01T00:00:00+00:00")
    seed(lens, "aaaaaaaaaaa2", "endpoint", "https://host/v1", "m", "2026-11-05T00:00:00+00:00")
    seed(lens, "aaaaaaaaaaa3", "endpoint", "https://host/v1", "other", "2026-11-06T00:00:00+00:00")      # other model
    seed(lens, "aaaaaaaaaaa4", "endpoint", "http://host:443/v1", "m", "2026-11-07T00:00:00+00:00")     # other scheme
    seed(lens, "aaaaaaaaaaa5", "endpoint", "https://host/V1", "m", "2026-11-08T00:00:00+00:00")         # path case
    seed(lens, "bbbbbbbbbbb1", "endpoint", "https://Bücher.example/v1", None, "2026-11-01T00:00:00+00:00")
    seed(lens, "bbbbbbbbbbb2", "endpoint", "https://xn--bcher-kva.example/v1/", None, "2026-11-02T00:00:00+00:00")
    seed(lens, "bbbbbbbbbbb3", "endpoint", "https://xn--bcher-kva.example/v1", "m", "2026-11-03T00:00:00+00:00")   # hint vs none
    # the older one corrected later: its updated_at moves, creation does not
    lens.correct("aaaaaaaaaaa1", corrections={"identity.name": "mine"})
    st, d = c.jget("/api/catalogue")
    sets = {tuple(sorted(s["members"])): s for s in d["duplicates"]}
    assert set(sets) == {("aaaaaaaaaaa1", "aaaaaaaaaaa2"), ("bbbbbbbbbbb1", "bbbbbbbbbbb2")}
    a = sets[("aaaaaaaaaaa1", "aaaaaaaaaaa2")]
    # 0.18.2 (R2): the correction is one more field, so the older, richer member is kept now
    assert a["kept"] == "aaaaaaaaaaa1" and a["members"] == ["aaaaaaaaaaa1", "aaaaaaaaaaa2"] and a["remove"] == ["aaaaaaaaaaa2"]
    assert sets[("bbbbbbbbbbb1", "bbbbbbbbbbb2")]["kept"] == "bbbbbbbbbbb2"
    rows = {m["model_id"]: m for m in d["models"]}
    assert rows["aaaaaaaaaaa1"]["dup"]["kept"] is True and rows["aaaaaaaaaaa2"]["dup"]["kept"] is False
    assert "dup" not in rows["aaaaaaaaaaa3"]


def test_at6_files_same_location_and_child_held(served, lens):
    app, rec, c = served
    seed(lens, "ccccccccccc1", "file", "/models/llama", created="2026-11-01T00:00:00+00:00")
    seed(lens, "ccccccccccc2", "file", "/models/llama", created="2026-11-02T00:00:00+00:00")
    seed(lens, "ccccccccccc3", "file", "/models/llama", created="2026-11-03T00:00:00+00:00")
    seed(lens, "ccccccccccc4", "file", "/models/llama/", created="2026-11-04T00:00:00+00:00")     # another string
    seed(lens, "ddddddddddd1", "file", "/models/child", parent="ccccccccccc1")
    st, d = c.jget("/api/catalogue")
    [s] = d["duplicates"]
    assert s["members"] == ["ccccccccccc3", "ccccccccccc2", "ccccccccccc1"] and s["kept"] == "ccccccccccc3"
    assert s["held"] == ["ccccccccccc1"] and s["remove"] == ["ccccccccccc2"]


def test_at6_dedupe_dry_run_lists_what_goes(served, lens):
    import json
    app, rec, c = served
    seed(lens, "aaaaaaaaaaa1", "endpoint", "https://host/v1", "m", "2026-11-01T00:00:00+00:00")
    seed(lens, "aaaaaaaaaaa2", "endpoint", "https://host/v1/", "m", "2026-11-05T00:00:00+00:00")
    lens.correct("aaaaaaaaaaa1", corrections={"identity.name": "mine", "identity.family": "x"})
    st, d = c.jget("/api/catalogue")
    ids = d["duplicates"][0]["remove"]
    assert ids == ["aaaaaaaaaaa1"]
    rec.on(lambda a: a[:1] == ["remove"] and "--dry-run" in a,
           out={"dry_run": True, "removed": [{"profile": {"id": "aaaaaaaaaaa1"}, "history": [{}, {}], "evals": [{}], "jobs": []}],
                "already_gone": [], "refused": [], "errors": [], "stopped": None})
    st, r = c.jpost("/api/remove/dry-run", {"values": {"model_ids": ids}})
    assert st == 200 and r["count"] == 1
    [item] = r["items"]
    assert (item["id"], item["history"], item["evals"], item["corrections"]) == ("aaaaaaaaaaa1", 2, 1, 2)
    assert isinstance(item["fields"], int) and item["fields"] >= 2                     # 0.18.3 (E4)
    argv = rec.captures[-1]
    assert "aaaaaaaaaaa1" in argv and "aaaaaaaaaaa2" not in argv and "--force" not in argv
    assert json.dumps(r).count("aaaaaaaaaaa2") == 0


# ---------------------------------------------------------------- AT7 static rules
def test_at7_new_scripts_listed_and_clean():
    from mll_gui import server
    html = (STATIC / "index.html").read_text()
    for name in ("widgets.js", "dupes.js"):
        assert name in server.SCRIPTS and f"/{name}" in server.FILES
        assert f'<script src="/{name}" defer></script>' in html
        assert html.index(f"/{name}") < html.index("/advanced.js") < html.index("/workspace.js")
    for name in ("widgets.js", "dupes.js", "newanalysis.js", "advanced.js", "endpoints.js", "workspace.js"):
        js = (STATIC / name).read_text()
        for word in FORBIDDEN + ["requestAnimationFrame", "setTimeout", "setInterval"]:
            assert word not in js, (name, word)
        assert re.search(r"https?://", js) is None, name
    adv = (STATIC / "advanced.js").read_text()
    na = (STATIC / "newanalysis.js").read_text()
    for js in (adv, na):                                               # the tick and the button are gone (owner)
        assert "keyless check first" not in js and 'text: "Keyless check"' not in js and "keyless-first" not in js
    w = (STATIC / "widgets.js").read_text()
    assert 'role: "switch"' in w and 'type: "button"' in w and '"/api/fs"' in w


def test_at7_readme_and_start_page_name_the_fs_o3_extension():
    readme = (ROOT / "README.md").read_text()
    assert "/api/fs" in readme and "O3" in readme
    assert "Folder browser (0.17.0)" in (STATIC / "advanced.js").read_text()
