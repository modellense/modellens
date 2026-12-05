# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.19.0 (plan, contract contract-v0.44.0.md): the Prompt sets
view's server side (list/show captures, save → `mll prompts import` with a 0600 docdir file deleted after the run, remove
with a typed name, limits and 413, per-field errors, no secret-shaped prompt echoed), the `prompt_sets` list source and
`probe --prompts` (strict select; refused in New's list mode). The page side is in tests/js/v0190.test.js. The core's
`mll prompts` is mocked: the command tree gets the four commands (gfix.tree_with) and the recorder answers captures."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

import gfix

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"


def prompts_tree():
    t = gfix.real_tree()
    cmds = [
        {"path": ["prompts", "list"], "help": None, "epilog": None, "sends_requests": False,
         "params": [gfix.param("as_json", ["--json"], "flag")]},
        {"path": ["prompts", "show"], "help": None, "epilog": None, "sends_requests": False,
         "params": [gfix.param("name", ["name"], param="argument", metavar="NAME"), gfix.param("as_json", ["--json"], "flag")]},
        {"path": ["prompts", "import"], "help": None, "epilog": None, "sends_requests": False,
         "params": [gfix.param("name", ["name"], param="argument", metavar="NAME"),
                    gfix.param("file", ["file"], "path", param="argument", metavar="FILE"),
                    gfix.param("replace", ["--replace"], "flag")]},
        {"path": ["prompts", "remove"], "help": None, "epilog": None, "sends_requests": False,
         "params": [gfix.param("name", ["name"], param="argument", metavar="NAME"), gfix.param("yes", ["--yes"], "flag")]},
    ]
    have = {tuple(c["path"]) for g in t for c in g["commands"]}
    core = next(g for g in t if g["group"].startswith("Core"))
    core["commands"].extend(c for c in cmds if tuple(c["path"]) not in have)      # a core without them (until 0.44.0)
    for c in core["commands"]:
        if c["path"] == ["probe"] and not any("--prompts" in p.get("opts", []) for p in c["params"]):
            c["params"].append(gfix.param("prompts", ["--prompts"], metavar="NAME"))
    return t


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec, tree=prompts_tree())
    yield app, rec, client
    gfix.stop(srv)


def doc(n=2, **over):
    d = {"description": "my set", "probes": [{"id": f"p{i}", "prompt": f"What is {i}?", "max_tokens": 64, "note": None}
                                             for i in range(n)]}
    d.update(over)
    return d


# ---------------------------------------------------------------- reads
def test_list_and_show_are_captures_and_mask_secret_shaped_prompts(served):
    app, rec, c = served
    rec.on(lambda a: a[:3] == ["prompts", "list", "--json"],
           out={"prompt_sets": [{"name": "mine", "sha256": "ab" * 32, "probes": 2, "description": None, "bytes": 120},
                                {"name": "BAD NAME", "sha256": "x", "probes": 1, "description": None, "bytes": 1}],
                "warnings": ["broken: probes[0].id: invalid"]})
    st, d = c.jget("/api/prompts")
    assert st == 200 and [r["name"] for r in d["prompt_sets"]] == ["mine"] and d["max_set_bytes"] == 32768
    assert d["warnings"] == ["broken: probes[0].id: invalid"]
    rec.on(lambda a: a[:2] == ["prompts", "show"],
           out={"name": "mine", "sha256": "ab" * 32, "description": None, "bytes": 120,
                "probes": [{"id": "a", "prompt": "Hello?", "max_tokens": 16, "note": None},
                           {"id": "b", "prompt": "use " + gfix.KEY, "max_tokens": 16, "note": "n"}]})
    st, d = c.jget("/api/prompts/set?name=mine")
    assert st == 200 and rec.captures[-1] == ["prompts", "show", "--json", "--", "mine"]
    assert d["probes"][0]["prompt"] == "Hello?" and d["probes"][1] == {"id": "b", "prompt": None, "masked": True,
                                                                         "max_tokens": 16, "note": "n"}
    assert d["masked"] == 1 and gfix.KEY not in json.dumps(d)
    assert rec.started == []                                                  # reads never use the run slot


def test_show_refuses_a_bad_name_and_reports_unknown(served):
    app, rec, c = served
    for q in ("name=Bad", "name=abcd12", "name=a&name=b", "x=1", ""):
        st, d = c.jget("/api/prompts/set?" + q)
        assert st == 400, q
    rec.on(lambda a: a[:2] == ["prompts", "show"], code=1, err="Error: no prompt set named nope")
    st, d = c.jget("/api/prompts/set?name=nope")
    assert st == 404 and "nope" in d["stderr"]


def test_without_the_core_commands_the_view_says_so(lens):
    rec = gfix.Recorder()
    tree = [{**g, "commands": [c for c in g["commands"] if c["path"][:1] != ["prompts"]]} for g in gfix.real_tree()]
    app, srv, c = gfix.serve(lens, rec, tree=tree)       # a core without `mll prompts`
    try:
        st, d = c.jget("/api/prompts")
        assert st == 503 and "0.44.0" in d["error"]
        st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": doc()})
        assert st == 503 and rec.started == []
    finally:
        gfix.stop(srv)


# ---------------------------------------------------------------- save
def test_save_writes_a_private_json_file_runs_import_and_deletes_it(served):
    app, rec, c = served
    seen = {}

    def on_launch(job):
        path = job.args[-1]
        st = os.stat(path)
        seen["mode"] = stat.S_IMODE(st.st_mode)
        seen["doc"] = json.loads(Path(path).read_text("utf-8"))
        seen["dir"] = os.path.dirname(path)
        seen["path"] = path
    rec.on_launch = on_launch
    st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": doc(2, probes=[
        {"id": "a", "prompt": "Ünïcode?", "max_tokens": None, "note": ""}, {"id": "b", "prompt": "Two", "max_tokens": "12"}])})
    assert st == 200, d
    assert rec.started[-1][:4] == ["prompts", "import", "--", "mine"] and len(rec.started[-1]) == 5
    assert seen["mode"] == 0o600 and seen["dir"] == app.runner.docdir()
    assert seen["doc"] == {"version": 1, "description": "my set",
                           "probes": [{"id": "a", "prompt": "Ünïcode?", "max_tokens": 256, "note": None},
                                      {"id": "b", "prompt": "Two", "max_tokens": 12, "note": None}]}
    assert not os.path.exists(seen["path"]) and app.prompts.files == set()
    st, j = c.jget(f"/api/jobs/{d['job']}")
    assert j["done"] and j["exit"] == 0


def test_replacing_save_needs_the_typed_name(served):
    app, rec, c = served
    body = {"name": "mine", "doc": doc(), "replace": True}
    for typed in (None, "", "other", 3):
        st, d = c.jpost("/api/prompts/save", {**body, **({"typed": typed} if typed is not None else {})})
        assert st == 400 and "type the set's name" in d["error"]
    assert rec.started == []
    st, d = c.jpost("/api/prompts/save", {**body, "typed": " mine "})
    assert st == 200 and rec.started[-1][:5] == ["prompts", "import", "--replace", "--", "mine"]


@pytest.mark.parametrize("name", ["", "Mine", "-x", "a" * 41, "abcd", "0123456789ab", "x y", None, 5])
def test_save_refuses_bad_names(served, name):
    app, rec, c = served
    st, d = c.jpost("/api/prompts/save", {"name": name, "doc": doc()})
    assert st == 400 and d["fields"][0]["path"] == "name" and rec.started == []


def test_save_reports_every_problem_per_field_without_values(served):
    app, rec, c = served
    secret_prompt = "please use " + gfix.KEY
    bad = {"description": "d" * 201, "extra": 1,
           "probes": [{"id": "Bad Id", "prompt": "", "max_tokens": 0},
                      {"id": "ok", "prompt": "x" * 4001, "max_tokens": 1025, "note": "n" * 201},
                      {"id": "ok", "prompt": secret_prompt, "max_tokens": True, "colour": "red"},
                      "not an object"]}
    st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": bad})
    assert st == 400 and rec.started == []
    paths = {(f["path"], f["problem"]) for f in d["fields"]}
    assert ("extra", "unknown field") in paths and ("description", "longer than 200 characters") in paths
    assert ("probes[0].id", "1-40 of a-z, 0-9, _ and -") in paths and ("probes[0].prompt", "empty") in paths
    assert ("probes[0].max_tokens", "a whole number 1-1024") in paths
    assert ("probes[1].prompt", "longer than 4000 characters") in paths and ("probes[1].max_tokens", "a whole number 1-1024") in paths
    assert ("probes[1].note", "longer than 200 characters") in paths
    assert ("probes[2].id", "used twice in this set") in paths and ("probes[2].colour", "unknown field") in paths
    assert ("probes[2].prompt", "looks like a secret (a key shape); not saved") in paths
    assert ("probes[2].max_tokens", "a whole number 1-1024") in paths and ("probes[3]", "must be an object") in paths
    text = json.dumps(d)
    assert gfix.KEY not in text and "x" * 50 not in text and "d" * 50 not in text


def test_save_probe_count_limits(served):
    app, rec, c = served
    for probes in ([], [{"id": f"p{i}", "prompt": "q"} for i in range(33)], "x"):
        st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": {"probes": probes}})
        assert st == 400 and d["fields"][0]["path"] == "probes"
    st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": {"probes": [{"id": f"p{i}", "prompt": "q"} for i in range(32)]}})
    assert st == 200


def test_save_over_the_set_size_is_413_below_max_body(served):
    from mll_gui import promptflows, server
    app, rec, c = served
    probes = [{"id": f"p{i}", "prompt": "é" * 1000, "max_tokens": 1} for i in range(17)]   # ~34 KB of UTF-8, < 64 KiB body
    body = json.dumps({"name": "mine", "doc": {"probes": probes}}, ensure_ascii=False).encode("utf-8")
    assert len(body) < server.MAX_BODY
    st, _, data = c.post("/api/prompts/save", body)
    d = json.loads(data)
    assert st == 413 and "32768" in d["error"] and rec.started == [] and app.prompts.files == set()
    small = {"probes": probes[:15]}
    assert promptflows.canonical_bytes(promptflows.check_doc(small, [])[0]) <= promptflows.MAX_SET_BYTES
    st, _, _ = c.post("/api/prompts/save", json.dumps({"name": "mine", "doc": small}, ensure_ascii=False).encode("utf-8"))
    assert st == 200


def test_save_field_errors_from_the_cli_lines(served):
    app, rec, c = served
    rec.job_code = 2
    rec.job_lines = [("err", "Error: probes[1].prompt: longer than 4000 characters"), ("err", "Error: name: already used"),
                     ("err", "progress: something else")]
    st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": doc()})
    assert st == 200
    st, j = c.jget(f"/api/jobs/{d['job']}")
    assert j["exit"] == 2 and j["fields"] == [{"path": "probes[1].prompt", "problem": "longer than 4000 characters"},
                                              {"path": "name", "problem": "already used"}]
    assert app.prompts.files == set()


def test_save_while_busy_is_409_and_leaves_no_file(served):
    app, rec, c = served
    rec.hold = True
    st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": doc()})
    assert st == 200 and len(app.prompts.files) == 1
    st, d2 = c.jpost("/api/prompts/save", {"name": "other", "doc": doc()})
    assert st == 409 and len(app.prompts.files) == 1 and len(rec.started) == 1
    rec.release(0)
    assert app.prompts.files == set() and not any(Path(app.runner.docdir()).glob("prompts-*"))


def test_save_refuses_unknown_body_fields_and_runs_only_by_post(served):
    app, rec, c = served
    st, d = c.jpost("/api/prompts/save", {"name": "mine", "doc": doc(), "argv": ["x"]})
    assert st == 400 and "unexpected" in d["error"]
    st, _, _ = c.get("/api/prompts/save")
    assert st == 405
    st, _, _ = c.post("/api/prompts/save", {"name": "mine", "doc": doc()}, headers={"Origin": "http://evil.example"})
    assert st == 403 and rec.started == []


# ---------------------------------------------------------------- remove
def test_remove_needs_the_typed_name(served):
    app, rec, c = served
    for typed in (None, "", "mine2", ["mine"]):
        st, d = c.jpost("/api/prompts/remove", {"name": "mine", **({"typed": typed} if typed is not None else {})})
        assert st == 400
    st, d = c.jpost("/api/prompts/remove", {"name": "Mine!", "typed": "Mine!"})
    assert st == 400 and rec.started == []
    st, d = c.jpost("/api/prompts/remove", {"name": "mine", "typed": "mine"})
    assert st == 200 and rec.started == [["prompts", "remove", "--yes", "--", "mine"]]
    st, d = c.jpost("/api/prompts/remove", {"name": "mine", "typed": "mine", "yes": True})
    assert st == 400


# ---------------------------------------------------------------- list source and probe --prompts
def test_prompt_sets_list_source(served, monkeypatch):
    import modellens.plugin_api as plugin_api
    app, rec, c = served
    monkeypatch.setattr(plugin_api, "prompt_set_names", lambda: [{"name": "mine", "sha256": "a", "probes": 2},
                                                                 {"name": gfix.KEY, "sha256": "b", "probes": 1},
                                                                 {"name": None}], raising=False)
    st, d = c.jget("/api/reads/lists")
    assert st == 200 and d["prompt_sets"] == ["mine"]
    monkeypatch.delattr(plugin_api, "prompt_set_names", raising=False)
    st, d = c.jget("/api/reads/lists")
    assert d["prompt_sets"] == []

    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(plugin_api, "prompt_set_names", boom, raising=False)
    st, d = c.jget("/api/reads/lists")
    assert st == 200 and d["prompt_sets"] == []


def test_probe_prompts_is_a_strict_list_field_and_refused_in_list_mode(served):
    from mll_gui import introspect
    app, rec, c = served
    probe = {f["name"]: f for g in app.forms for cmd in g["commands"] if cmd["path"] == ["probe"] for f in cmd["fields"]}
    assert probe["prompts"]["widget"] == "list" and (probe["prompts"]["source"], probe["prompts"]["strict"]) == ("prompt_sets", True)
    assert "prompt_sets" in introspect.LIST_SOURCES
    st, d = c.jpost("/api/plan", {"path": ["probe"], "values": {"prompts": "mine"}, "targets_text": "http://127.0.0.1:9/v1 m\n"})
    assert st == 403 and "prompts" in d["error"] and rec.started == []


def test_prompt_routes_and_scripts_are_allow_listed():
    from mll_gui import server
    assert server.PROMPT_ROUTES == {"/api/prompts/save": "save", "/api/prompts/remove": "remove"}
    assert {"/api/prompts", "/api/prompts/set"} <= set(server.CAPTURE_GETS)
    for name in ("wizard.js", "prompts.js"):
        assert name in server.SCRIPTS and server.FILES[f"/{name}"] == (name, "text/javascript; charset=utf-8")
        assert server.SCRIPTS.index(name) < server.SCRIPTS.index("contextmenu.js")
    html = (STATIC / "index.html").read_text()
    assert '<a href="#/prompts" id="umenu-prompts" role="menuitem" tabindex="-1">Prompt sets</a>' in html   # 0.24.0 (owner): in Options


def test_readme_and_changelog_name_the_view_the_wizard_and_o3():
    readme = (ROOT / "README.md").read_text()
    assert "Prompt sets" in readme and "Guided" in readme and "mll prompts import" in readme and "O3" in readme
    ch = (ROOT / "CHANGELOG.md").read_text()
    assert "0.19.0" in ch.split("## [", 2)[1] or "Unreleased" in ch.split("## [", 2)[1]



def test_wr_m4_advanced_never_runs_the_writing_prompts_subcommands():
    from mll_gui import introspect
    for sub in ("import", "remove", "new"):
        cmd = {"path": ["prompts", sub], "params": []}
        assert introspect.excluded_reason(cmd) and introspect.route_of(cmd) is None
    assert introspect.excluded_reason({"path": ["prompts", "list"], "params": []}) is None
