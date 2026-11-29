# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Revision M3: the server resolves every command path against command_tree() itself and refuses what the page would
hide: excluded commands (403), remove outside /api/remove/* and request commands outside plan→confirm (409, naming
the route), the opposite (409), flow-owned flags (400), unknown params (400). Nothing is run on a refusal."""
import pytest


@pytest.fixture
def served(lens):
    import gfix
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def served_with(lens, tree):
    import gfix
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec, tree=tree)
    return rec, srv, client


@pytest.mark.parametrize("route", ["/api/run", "/api/plan"])
@pytest.mark.parametrize("path", [["serve"], ["shell"], ["gui"], ["!"], ["nope"], ["fingerprint"], [], "probe",
                                  ["probe", "x"]])
def test_excluded_or_unknown_commands_403(served, route, path):
    app, rec, c = served
    st, doc = c.jpost(route, {"path": path, "values": {}})
    assert st in (400, 403)
    if isinstance(path, list) and path and path[0] in ("serve", "shell", "gui", "!"):
        assert st == 403
    assert rec.started == [] and rec.captures == []


def test_secret_taking_command_refused(lens):
    import gfix
    extra = {"path": ["leak"], "help": None, "epilog": None, "plugin": "test", "sends_requests": False,
             "params": [gfix.param("api_key", ["--api-key"], secret=True)]}
    rec, srv, c = served_with(lens, gfix.tree_with(extra))
    try:
        st, doc = c.jpost("/api/run", {"path": ["leak"], "values": {}})
        assert st == 403 and "secret" in doc["error"]
        assert rec.started == []
    finally:
        gfix.stop(srv)


def test_remove_only_through_remove_routes(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["remove"], "values": {"model_ids": ["aaaa11112222"]}})
    assert st == 409 and "/api/remove/dry-run" in doc["error"]
    st, doc = c.jpost("/api/plan", {"path": ["remove"], "values": {"model_ids": ["aaaa11112222"]}})
    assert st == 409 and "/api/remove/dry-run" in doc["error"]
    assert rec.started == [] and rec.captures == []


@pytest.mark.parametrize("path", [["probe"], ["drift"], ["evaluate"]])      # refine is local (2026-11-29)
def test_request_commands_only_through_plan(served, path):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": path, "values": {}})
    assert st == 409 and "/api/plan" in doc["error"]
    assert rec.started == [] and rec.captures == []


def test_plain_commands_not_through_plan(served):
    app, rec, c = served
    st, doc = c.jpost("/api/plan", {"path": ["list"], "values": {}})
    assert st == 409 and "/api/run" in doc["error"]
    assert rec.captures == []


@pytest.mark.parametrize("route,path,name", [("/api/run", ["list"], "plan_only"),
                                             ("/api/plan", ["probe"], "plan_only"),
                                             ("/api/plan", ["probe"], "plan_json"),
                                             ("/api/plan", ["drift"], "plan_only"),
                                             ("/api/remove/dry-run", None, "yes"),
                                             ("/api/remove/dry-run", None, "dry_run")])
def test_flow_owned_flags_400(served, route, path, name):
    app, rec, c = served
    body = {"values": {name: True, "base_url": "https://h/v1", "pid": "abcdef012345"}}
    if path is not None:
        body["path"] = path
    else:
        body["values"] = {name: True, "model_ids": ["aaaa11112222"]}
    st, doc = c.jpost(route, body)
    assert st == 400
    assert rec.started == [] and rec.captures == []


def test_unknown_param_400(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["list"], "values": {"db": "/tmp/other.db"}})
    assert st == 400 and "db" in doc["error"]
    st, doc = c.jpost("/api/run", {"path": ["list"], "values": {}, "argv": ["--db=/x"]})
    assert st == 400
    assert rec.started == []


def test_run_route_starts_a_job_with_the_built_argv(served):
    app, rec, c = served
    rec.job_lines = [("out", "hello")]
    st, doc = c.jpost("/api/run", {"path": ["list"], "values": {"family": "llama"}})
    assert st == 200
    assert rec.started == [["list", "--family=llama"]]
    assert doc["cmdline"] == "mll list --family=llama"
    st, j = c.jget(f"/api/jobs/{doc['job']}?since=0")
    assert st == 200 and j["done"] and j["exit"] == 0
    assert [ln["t"] for ln in j["lines"]] == ["hello"]


def test_one_job_at_a_time(served):
    app, rec, c = served
    rec.hold = True
    st, doc = c.jpost("/api/run", {"path": ["list"], "values": {}})
    assert st == 200
    st, doc2 = c.jpost("/api/run", {"path": ["doctor"], "values": {}})
    assert st == 409 and "a job is running" in doc2["error"]
    rec.release()
    st, doc3 = c.jpost("/api/run", {"path": ["doctor"], "values": {}})
    assert st == 200
    assert rec.started == [["list"], ["doctor"]]


# ---------------------------------------------------------------- 0.2.1 (owner O1, plan v0.24.0 B2): show -o/--overwrite
def test_021_show_form_has_no_output_file_fields():
    import gfix
    from mll_gui import introspect
    tree = gfix.real_tree()
    show = introspect.find(tree, ["show"])
    names = {p["name"] for p in show["params"]}
    assert {"o", "overwrite", "fmt"} <= names              # the core offers them (0.24.0)
    form = introspect.form(show, False)
    fields = {f["name"] for f in form["fields"]}
    assert "fmt" in fields and "o" not in fields and "overwrite" not in fields
    assert not any(f["opt"] in ("-o", "--overwrite") for f in form["fields"])


@pytest.mark.parametrize("values", [{"pid": "aaaa11112222", "o": "/tmp/x.json"},
                                    {"pid": "aaaa11112222", "o": "/tmp/x.json", "overwrite": True},
                                    {"pid": "aaaa11112222", "overwrite": True},
                                    {"pid": "aaaa11112222", "fmt": "json", "o": "~/.zshrc", "overwrite": True}])
def test_021_run_with_output_file_is_403_and_runs_nothing(served, values, tmp_path):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["show"], "values": values})
    assert st == 403 and "writing files from the GUI is not offered; use the terminal" in doc["error"]
    assert rec.started == [] and rec.captures == []


def test_021_run_show_with_format_json_runs(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["show"], "values": {"pid": "aaaa11112222", "fmt": "json",
                                                                 "o": None, "overwrite": False}})
    assert st == 200, doc
    args = rec.started[-1][0] if isinstance(rec.started[-1], tuple) else rec.started[-1]
    flat = " ".join(map(str, args))
    assert "--format=json" in flat or "--format json" in flat
    assert "-o" not in flat.split() and "--overwrite" not in flat


# ---------------------------------------------------------------- work review R2: values `==` False are not blank
SMUGGLED = [{"o": 0}, {"o": 0.0}, {"o": "0"}, {"o": "false"}, {"overwrite": 1}, {"o": 0, "overwrite": 1}]


@pytest.mark.parametrize("route", ["/api/run", "/api/plan"])
@pytest.mark.parametrize("extra", SMUGGLED)
def test_r2_falsy_looking_output_values_are_refused(served, route, extra):
    app, rec, c = served
    st, doc = c.jpost(route, {"path": ["show"], "values": {"pid": "aaaa11112222", **extra}})
    assert st == 403 and "writing files from the GUI is not offered" in doc["error"]
    assert rec.started == [] and rec.captures == []


@pytest.mark.parametrize("opts", [["-o0"], ["-o0.0"], ["--overwrite"], ["--format=json", "-ofalse"]])
def test_r2_confirm_refuses_a_stored_argv_with_an_output_file(served, opts):
    from mll_gui import argv
    app, rec, c = served
    b = argv.Built(path=["show"], opts=list(opts), positionals=["aaaa11112222"], model_ids=["aaaa11112222"])
    tok = app.flows.plans.issue({"built": b, "path": ["show"], "doc": {"plan_only": True, "targets": []}})
    st, doc = c.jpost("/api/confirm", {"token": tok})
    assert st == 403 and "writing files from the GUI is not offered" in doc["error"]
    assert rec.started == [] and rec.captures == []


def test_r2_blank_values_still_pass(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["show"], "values": {"pid": "aaaa11112222", "o": "", "overwrite": False}})
    assert st == 200, doc


@pytest.mark.parametrize("extra", [{"targets": "/tmp/t.txt"}, {"parallel": 2}, {"host_interval": 1.0},
                                   {"same_key": True}])
def test_probe_targets_options_are_refused(served, extra):
    """core 0.35.0 (plan v0.35.0 §6): a multi-target probe never starts from the GUI."""
    app, rec, c = served
    st, doc = c.jpost("/api/plan", {"path": ["probe"], "values": {"base_url": "http://127.0.0.1:1/v1", **extra}})
    assert st == 403 and "New analysis → List" in doc["error"]          # 0.7.0 (work review m2)
    assert rec.started == [] and rec.captures == []
