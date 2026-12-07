# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Work review v0.23.0 fix round (F1-F11) and field trial T1-T2: drift --history through /api/run only, the
cross-site check and capture cap on GET routes that start a subprocess, modify's remote backend and secret-looking
params refused, unknown credentials treated as sent (W3), `Usage: mll`, the page's ack/loadLists order, a busy slot
keeping the confirm token, Stop before the process group exists, flag on/off forms, 500 without a traceback, and the
cost line on a veto."""
import copy
import json
import os
import re
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

import gfix

PID = "abcdef012345"
STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def served_with(lens, tree):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec, tree=tree)
    return app, rec, srv, client


# ---------------------------------------------------------------- F1: drift --history through /api/run

def test_f1_drift_history_runs_without_a_plan(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["drift"], "values": {"pid": PID, "show_history": True}})
    assert st == 200, doc
    assert rec.started == [["drift", "--history", "--", PID]] and rec.captures == []


def test_f1_drift_history_with_its_own_options(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["drift"], "values": {"pid": PID, "show_history": True, "limit": 5,
                                                                 "as_json": True, "verbose": True}})
    assert st == 200, doc
    assert rec.started == [["drift", "--history", "--limit=5", "--json", "--verbose", "--", PID]]


@pytest.mark.parametrize("extra", [{"intensity": 3}, {"auth_header": "bearer"}, {"no_tokenizer": True},
                                   {"max_cost": "1"}])
def test_f1_drift_history_refuses_request_options(served, extra):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["drift"], "values": {"pid": PID, "show_history": True, **extra}})
    assert st == 400, doc
    assert "--history" in doc["error"]
    assert rec.started == [] and rec.captures == []


def test_f1_plain_drift_still_needs_plan_confirm(served):
    app, rec, c = served
    for values in ({"pid": PID}, {"pid": PID, "show_history": False}):
        st, doc = c.jpost("/api/run", {"path": ["drift"], "values": values})
        assert st == 409 and "/api/plan" in doc["error"]
    assert rec.started == []


def test_f1_plan_names_run_for_history(served):
    app, rec, c = served
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID, "show_history": True}})
    assert st == 409 and "/api/run" in doc["error"]
    assert rec.captures == [] and rec.started == []


def test_f1_form_names_the_history_flag(served):
    app, rec, c = served
    st, doc = c.jget("/api/tree")
    forms = {f["label"]: f for g in doc["groups"] for f in g["commands"]}
    assert forms["drift"]["history_flag"] == "show_history"
    assert forms["probe"].get("history_flag") is None
    assert "history_flag" in (STATIC / "advanced.js").read_text()


# ---------------------------------------------------------------- F2: GET routes that start a subprocess

SUBPROCESS_GETS = ["/api/start", "/api/reads/endpoints", "/api/reads/packs"]


@pytest.mark.parametrize("path", SUBPROCESS_GETS + ["/api/reads/models", "/api/tree"])
@pytest.mark.parametrize("headers", [{"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                                     {"Sec-Fetch-Site": "same-site"}, {"Origin": "null"}])
def test_f2_cross_site_gets_refused(served, path, headers):
    app, rec, c = served
    st, doc = c.jget(path, headers)
    assert st == 403, doc
    assert rec.captures == []


@pytest.mark.parametrize("headers", [{}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "none"},
                                     {"Origin": "SELF"}])
def test_f2_same_origin_gets_allowed(served, headers):
    app, rec, c = served
    h = {k: (f"http://{c.host}" if v == "SELF" else v) for k, v in headers.items()}
    st, doc = c.jget("/api/reads/endpoints", h)
    assert st == 200 and rec.captures == [["endpoints", "--json"]]


def test_f2_static_files_not_refused_for_navigation(served):
    app, rec, c = served
    st, _, _ = c.get("/", {"Sec-Fetch-Site": "cross-site"})
    assert st == 200


def test_f2_one_capture_at_a_time_per_route(served):
    app, rec, c = served
    entered, release = threading.Event(), threading.Event()
    orig = rec.capture

    def slow(args):
        if list(args[:2]) == ["endpoints", "--json"]:
            entered.set()
            assert release.wait(20)
        return orig(args)
    rec.capture = slow
    first = {}
    t = threading.Thread(target=lambda: first.update(r=c.jget("/api/reads/endpoints")))
    t.start()
    try:
        assert entered.wait(20)
        st, doc = c.jget("/api/reads/endpoints")
        assert st == 429 and "already running" in doc["error"]
        st, _ = c.jget("/api/reads/packs")                 # another route is not held up
        assert st == 200
    finally:
        release.set()
        t.join(20)
    assert first["r"][0] == 200
    st, _ = c.jget("/api/reads/endpoints")
    assert st == 200


# ---------------------------------------------------------------- F3: modify (frozen plugin) in the GUI

def _modify_tree():
    t = [g for g in copy.deepcopy(gfix.real_tree())]
    for g in t:
        g["commands"] = [x for x in g["commands"] if x["path"] != ["modify"]]
    mod = {"path": ["modify"], "help": None, "epilog": None, "plugin": "mll-modify", "sends_requests": False,
           "params": [gfix.param("pid", ["pid"], param="argument", metavar="MODEL_ID"),
                      gfix.param("modifier", ["modifier"], param="argument"),
                      gfix.param("params", ["--params"]),
                      gfix.param("sets", ["-p"], kind="multiple", nargs=1),
                      gfix.param("do_apply", ["--apply"], kind="flag")]}
    t.append({"group": "mll-modify 9.9", "commands": [mod]})
    return t


def _seed(lens, kind, pid):
    from modellens.plugin_api import Target
    from modellens.refine import build_profile
    loc = "https://api.example.com/v1" if kind == "endpoint" else "/tmp/some-model"
    p = build_profile(Target(kind=kind, location=loc, model_hint="m" if kind == "endpoint" else None,
                             api_style="openai" if kind == "endpoint" else None), [])
    p.id = pid
    lens.store.save(p)


FILE_PID, EP_PID = "aaaa00001111", "bbbb00002222"


@pytest.fixture
def modify_served(lens):
    _seed(lens, "file", FILE_PID)
    _seed(lens, "endpoint", EP_PID)
    app, rec, srv, c = served_with(lens, _modify_tree())
    yield rec, c
    gfix.stop(srv)


@pytest.mark.parametrize("values", [
    {"pid": FILE_PID, "modifier": "lora_finetune", "sets": ["backend=openai"], "do_apply": True},
    {"pid": FILE_PID, "modifier": "lora_finetune", "sets": ['backend="openai"'], "do_apply": True},
    {"pid": FILE_PID, "modifier": "lora_finetune", "params": '{"backend": "openai"}', "do_apply": True},
    {"pid": FILE_PID, "modifier": "lora_finetune", "sets": ["base_url=https://x.example/v1"], "do_apply": True},
    {"pid": EP_PID, "modifier": "lora_finetune", "do_apply": True},
])
def test_f3_modify_that_sends_to_a_remote_api_is_refused(modify_served, values):
    rec, c = modify_served
    st, doc = c.jpost("/api/run", {"path": ["modify"], "values": values})
    assert st == 409, doc
    # 0.2.0: every `modify --apply` is refused here (Modify tab: dry run → apply); still refused
    assert "use the Modify tab" in doc["error"] or "sends data to a remote API: use the terminal" in doc["error"]
    assert rec.started == []


@pytest.mark.parametrize("item", ["api_key=sk-abc", "token=abc", "hf_token=abc", "secret=x", "password=x",
                                  "openai_key=x", "API_KEY=x"])
def test_f3_secret_looking_params_refused(modify_served, item):
    rec, c = modify_served
    for values in ({"pid": FILE_PID, "modifier": "quantize", "sets": [item]},
                   {"pid": FILE_PID, "modifier": "quantize", "params": json.dumps({item.split("=")[0]: "v"})}):
        st, doc = c.jpost("/api/run", {"path": ["modify"], "values": values})
        assert st == 400, doc
        assert "secret" in doc["error"] and "terminal" in doc["error"]
        assert "sk-abc" not in json.dumps(doc)
    assert rec.started == []


def test_f3_local_modify_still_runs(modify_served):
    """0.2.0: a local `modify --apply` now runs only through the Modify tab's dry run → apply; the
    Advanced form keeps dry runs (with the 0.1.0 checks)."""
    rec, c = modify_served
    st, doc = c.jpost("/api/run", {"path": ["modify"], "values": {"pid": FILE_PID, "modifier": "quantize",
                                                                  "sets": ["backend=int4", "keyring=x"],
                                                                  "do_apply": True}})
    assert st == 409 and "use the Modify tab" in doc["error"], doc
    st, doc = c.jpost("/api/run", {"path": ["modify"], "values": {"pid": FILE_PID, "modifier": "quantize",
                                                                  "sets": ["backend=int4", "keyring=x"]}})
    assert st == 200, doc
    st, doc = c.jpost("/api/run", {"path": ["modify"], "values": {"pid": EP_PID, "modifier": "lora_finetune"}})
    assert st == 200, doc                                   # a dry run (no --apply) sends nothing
    assert len(rec.started) == 2


# ---------------------------------------------------------------- F4: unknown credentials count as sent (W3)

def _unknown_doc(host_class="public"):
    d = gfix.plan_doc("paidthing", host_class=host_class)
    d["targets"][0]["credentials"] = {"sent": None, "reason": "unknown"}
    d["targets"][0]["stages"][0]["credentials"] = "unknown"
    return d


@pytest.fixture
def paid_served(lens):
    cmd = {"path": ["paidthing"], "help": None, "epilog": None, "plugin": "paid", "sends_requests": True,
           "params": []}
    app, rec, srv, c = served_with(lens, gfix.tree_with(cmd))
    yield rec, c
    gfix.stop(srv)


def test_f4_unknown_credentials_on_a_public_host_need_w3(paid_served):
    rec, c = paid_served
    rec.on_plan(_unknown_doc())
    st, d = c.jpost("/api/plan", {"path": ["paidthing"], "values": {}})
    assert st == 409 and [w["id"] for w in d["warnings"]] == ["W3"]
    assert "cannot tell where" in d["warnings"][0]["text"] and "token" not in d   # 0.32.0 wording
    st, d = c.jpost("/api/plan", {"path": ["paidthing"], "values": {}, "acks": ["W3"]})
    assert st == 200 and d["token"]


def test_f4_unknown_credentials_on_loopback_no_warning(paid_served):
    rec, c = paid_served
    rec.on_plan(_unknown_doc("loopback"))
    st, d = c.jpost("/api/plan", {"path": ["paidthing"], "values": {}})
    assert st == 200 and d["warnings"] == []


def test_f4_unknown_credentials_on_a_keyed_probe(served):
    app, rec, c = served
    d = gfix.plan_doc()
    d["targets"][0]["credentials"] = {"sent": None, "reason": "unknown"}
    rec.on_plan(d)
    st, r = c.jpost("/api/plan", {"path": ["probe"], "values": {"base_url": "https://api.example.com/v1"},
                                  "keyless_check": False})
    assert st == 409 and [w["id"] for w in r["warnings"]] == ["W3"]


def test_f4_page_shows_unknown_credentials():
    js = (STATIC / "advanced.js").read_text()
    assert re.search(r"cred\.sent === null|cred\.sent == null", js)


# ---------------------------------------------------------------- F6: Usage: mll …

def test_f6_usage_names_mll(tmp_path):
    from mll_gui import argv, jobs
    assert "prog_name='mll'" in argv.PREFIX[-1]
    env = {**os.environ, "MODELLENS_HOME": str(tmp_path / "home"), "MODELLENS_DB": str(tmp_path / "cat.db"),
           "MODELLENS_PLUGINS": "none"}
    r = jobs.Runner(env=env, cwd=str(tmp_path), capture_timeout=60)
    cap = r.capture(["drift"])
    assert cap.code == 2
    assert "Usage: mll drift" in cap.err and "-c" not in cap.err.split("\n")[0]


# ---------------------------------------------------------------- F7, T2: the page

def _fn(js, name):
    m = re.search(r"async function " + name + r"\([^)]*\) \{\n(.*?)\n\}\n", js, re.S)
    assert m, name
    return m.group(1)


def test_f7_acks_read_before_the_plan_box_is_cleared():
    body = _fn((STATIC / "advanced.js").read_text(), "doPlan")
    # 0.5.0 (re-pinned): the plan box moved to the console; the form side is reset by resetPlanSide
    assert body.index("currentAcks()") < body.index("resetPlanSide()")


@pytest.mark.parametrize("name", ["doConfirm", "doRemove"])
def test_t2_lists_reloaded_after_runs(name):
    js = (STATIC / "advanced.js").read_text()
    body = _fn(js, name)
    if "return followJob(" in body:                  # 0.26.0: the run is followed by the one button's followJob
        body = _fn(js, "followJob")
    assert "loadLists()" in body and body.index("watchJob(") < body.index("loadLists()")


def test_t2_lists_reloaded_after_the_keyless_check():
    """0.17.0: doKeyless is gone; the check runs inside doPlan (keylessThenPlan) and the
    lists are read again after it."""
    body = _fn((STATIC / "advanced.js").read_text(), "doPlan")
    assert "loadLists()" in body and body.index("keylessThenPlan(") < body.index("loadLists()")


# ---------------------------------------------------------------- F8: a busy slot keeps the confirm token

def test_f8_busy_at_start_keeps_the_token(served, lens):
    from test_plan_confirm import seed
    app, rec, c = served
    seed(lens)
    calls = []

    def when(a):
        calls.append(1)
        if len(calls) == 2:                     # the re-plan at confirm: another tab starts a run meanwhile
            rec.hold = True
            app.runner.start(["list"], ["list"])
        return True
    rec.on_plan(gfix.plan_doc("drift"), when=when)
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}})
    assert st == 200
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and "a job is running" in r["error"]
    rec.release()
    rec.hold = False
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 200, r
    assert rec.started[-1] == ["drift", "--", PID]


# ---------------------------------------------------------------- F9: Stop before the process group is known

def test_f9_stop_before_pgid_still_stops(tmp_path):
    from mll_gui import jobs
    s = tmp_path / "child.py"
    s.write_text("import time\ntime.sleep(120)\n")
    go = threading.Event()

    class Late(jobs.Runner):
        def _launch(self, job):
            def later():
                assert go.wait(20)
                jobs.Runner._launch(self, job)
            threading.Thread(target=later, daemon=True).start()

    r = Late(env={"PATH": os.environ.get("PATH", "")}, prefix=[sys.executable, str(s)], delays=(5.0, 5.0))
    job = r.start(["x"], ["x"])
    assert job.pgid is None
    stopper = threading.Thread(target=r.stop, args=(job.id,))
    stopper.start()
    assert job.wait_until(lambda j: j.stop_requested, 20)     # the request is recorded before the group exists
    go.set()
    stopper.join(30)
    assert not stopper.is_alive()
    assert job.wait_until(lambda j: j.done, 20)
    assert job.returncode is not None and job.returncode != 0
    assert job.signals and job.signals[0] == "SIGINT"


# ---------------------------------------------------------------- F10: flag forms

def test_f10_flag_emits_the_primary_long_opt():
    from mll_gui import argv
    cmd = {"path": ["t"], "params": [gfix.param("extra", ["-x", "--extra"], kind="flag",
                                                secondary_opts=["--no-extra"])]}
    assert argv.build(cmd, {"extra": True}).opts == ["--extra"]
    cmd = {"path": ["t"], "params": [gfix.param("v", ["-v"], kind="flag")]}
    assert argv.build(cmd, {"v": True}).opts == ["-v"]


def test_f10_real_tree_flags_have_no_off_form_in_opts():
    for g in gfix.real_tree():
        for c in g["commands"]:
            for p in c["params"]:
                assert "secondary_opts" in p
                assert not set(p["opts"]) & set(p["secondary_opts"])


# ---------------------------------------------------------------- F11: unexpected errors

def test_f11_unexpected_error_is_a_500_without_traceback(served, capfd):
    app, rec, c = served

    def boom(*a, **kw):
        raise sqlite3.OperationalError("database is locked <script>")
    app.reads.models = boom
    st, doc = c.jget("/api/reads/models")
    assert st == 500 and doc == {"error": "internal error"}
    app.flows.run = boom
    st, doc = c.jpost("/api/run", {"path": ["list"], "values": {}})
    assert st == 500 and doc == {"error": "internal error"}
    out, err = capfd.readouterr()
    assert out == "" and err == ""


# ---------------------------------------------------------------- T1: the cost line on a veto

def test_t1_cost_text_names_the_refusal():
    from mll_gui.flows import cost_text
    d = gfix.plan_doc(refused={"plugin": "cost", "reason": "estimate $0.01 > --max-cost $0.00"})
    d["plugins_ran"] = ["cost"]
    assert cost_text(d) == "refused by cost: estimate $0.01 > --max-cost $0.00"
    d = gfix.plan_doc()
    d["plugins_ran"] = ["cost"]
    assert cost_text(d) == "no estimate: mll-cost returned none"
    assert cost_text(gfix.plan_doc()) == "no estimate: mll-cost not loaded"
    d = gfix.plan_doc(refused={"plugin": "other", "reason": "no"})
    d["plugins_ran"] = ["cost", "other"]
    assert cost_text(d) == "no estimate: mll-cost returned none"


def test_t1_veto_at_plan_time_shows_the_refusal_as_cost(served, lens):
    from test_plan_confirm import seed
    app, rec, c = served
    seed(lens)
    d = gfix.plan_doc("drift", refused={"plugin": "cost", "reason": "too dear"})
    d["plugins_ran"] = ["cost"]
    rec.on_plan(d, code=1)
    st, r = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}})
    assert st == 409 and r["cost"] == "refused by cost: too dear"
