# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""§4.5 + revisions M4, m2, m15: plan → one-time token → confirm runs exactly the stored argv minus the flow's flags,
after re-planning and refusing on any change; tampered, reused and expired tokens refused; refusals show no token."""
import copy
import time

import pytest

import gfix

PID = "abcdef012345"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def seed(lens, pid=PID, location="https://api.example.com/v1"):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="endpoint", location=location, model_hint="m", api_style="openai"),
                      [Evidence(field="deployment.auth", value="required (bearer)", confidence=0.8,
                                source="keyless:auth")])
    p.id = pid
    return lens.store.save(p)


def drift_plan(served, lens, values=None):
    app, rec, c = served
    seed(lens)
    rec.on_plan(gfix.plan_doc("drift"))
    return c.jpost("/api/plan", {"path": ["drift"], "values": values or {"pid": PID}})


def test_plan_runs_plan_only_outside_the_slot_and_returns_a_token(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    assert st == 200
    assert rec.captures[-1] == ["drift", "--plan-only", "--json", "--", PID]
    assert rec.started == []
    assert len(doc["token"]) >= 40 and doc["plan"]["command"] == "drift"
    assert doc["cmdline"] == f"mll drift -- {PID}"
    assert doc["stored_auth"] == {PID: "required (bearer)"}


def test_plan_works_while_a_job_runs(served, lens):
    app, rec, c = served
    rec.hold = True
    c.jpost("/api/run", {"path": ["list"], "values": {}})
    st, doc = drift_plan(served, lens)
    assert st == 200 and doc["token"]


def test_confirm_runs_exactly_the_stored_argv(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    st, run = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 200
    assert rec.started == [["drift", "--", PID]]
    assert rec.captures[-1] == ["drift", "--plan-only", "--json", "--", PID]     # re-planned first (M4)
    assert run["cmdline"] == f"mll drift -- {PID}"


def test_drift_own_json_stays_at_confirm(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens, {"pid": PID, "as_json": True})
    assert rec.captures[-1] == ["drift", "--json", "--plan-only", "--", PID]
    c.jpost("/api/confirm", {"token": doc["token"]})
    assert rec.started == [["drift", "--json", "--", PID]]


def test_confirm_takes_only_the_token(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    for extra in ({"argv": ["drift", "--", "other"]}, {"path": ["drift"]}, {"values": {"pid": "x"}}):
        st, r = c.jpost("/api/confirm", {"token": doc["token"], **extra})
        assert st == 400
    assert rec.started == []
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})          # still valid: refused requests use nothing
    assert st == 200 and rec.started == [["drift", "--", PID]]


def test_reused_token_refused(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    assert c.jpost("/api/confirm", {"token": doc["token"]})[0] == 200
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and "token" in r["error"]
    assert len(rec.started) == 1


@pytest.mark.parametrize("tok", ["", "x", None, 5, "A" * 43])
def test_unknown_token_refused(served, lens, tok):
    app, rec, c = served
    drift_plan(served, lens)
    st, r = c.jpost("/api/confirm", {"token": tok})
    assert st in (400, 409)
    assert rec.started == []


def test_expired_token_refused(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    app.flows.plans.entries[doc["token"]]["created"] = time.monotonic() - 15 * 60 - 1
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409
    assert rec.started == []


def test_only_newest_16_tokens_kept(served, lens):
    app, rec, c = served
    toks = [drift_plan(served, lens)[1]["token"] for _ in range(17)]
    assert c.jpost("/api/confirm", {"token": toks[0]})[0] == 409
    assert c.jpost("/api/confirm", {"token": toks[-1]})[0] == 200


@pytest.mark.parametrize("change", ["host", "header", "model", "provider", "host_class", "stages", "command", "targets",
                                    "path", "port"])
def test_replan_mismatch_refused(served, lens, change):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    new = copy.deepcopy(doc["plan"])
    t = new["targets"][0]
    if change == "host":
        t["credentials"]["host"] = "evil.example"
    elif change == "header":
        t["credentials"]["header"] = "x-api-key"
    elif change == "model":
        t["model"] = "other"
    elif change == "provider":
        t["provider"] = "anthropic"
    elif change == "host_class":
        t["host_class"] = "loopback"
    elif change == "stages":
        t["stages"][0]["requests_max"] = 99
    elif change == "command":
        new["command"] = "probe"
    elif change == "targets":
        new["targets"].append(copy.deepcopy(t))
    elif change == "path":
        t["credentials"]["path_prefix"] = "/other"
    elif change == "port":
        t["credentials"]["port"] = 8443
    rec.on_plan(new)
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and "the plan changed; review it again" in r["error"]
    assert r["plan"] == new and "token" not in r
    assert rec.started == []


def test_replan_with_only_cost_change_is_fine(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    new = copy.deepcopy(doc["plan"])
    new["plugins"] = {"cost": {"usd": [0.1, 0.2]}}
    new["plugins_ran"] = ["cost"]
    rec.on_plan(new)
    assert c.jpost("/api/confirm", {"token": doc["token"]})[0] == 200


def test_replan_failure_refused(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    rec.on_plan({}, code=1, err="Error: no profile")
    rec.rules.insert(0, (lambda a: "--plan-only" in a, 1, "", "Error: no profile"))
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and rec.started == []


def test_veto_shows_refusal_and_no_token(served, lens):
    app, rec, c = served
    seed(lens)
    refused = {"plugin": "cost", "reason": "estimate $9 exceeds --max-cost 1"}
    rec.on_plan(gfix.plan_doc("drift", refused=refused), code=1, err="refused by plugin cost: ...")
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID, "max_cost": "1"}})
    assert st == 409
    assert doc["refused"] == refused and "token" not in doc and doc["plan"]["refused"] == refused
    assert rec.captures[-1] == ["drift", "--max-cost=1", "--plan-only", "--json", "--", PID]


@pytest.mark.parametrize("code,out,err", [(2, "", "Usage: mll probe ...\nError: --guardrail-level 3 is not available"),
                                          (1, "", "Error: unknown model ID 'zzzz'"),
                                          (0, "not json", ""), (0, "[1, 2]", ""), (0, '{"plan_only": false}', ""),
                                          (1, '{"x": 1}', "Error: boom")])
def test_no_document_is_an_error_with_stderr(served, lens, code, out, err):
    app, rec, c = served
    rec.rules.insert(0, (lambda a: "--plan-only" in a, code, out, err))
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}})
    assert st == 422
    assert "token" not in doc and doc["exit"] == code and doc["stderr"] == err.replace("\n", "\n")
    assert rec.started == []


def test_prefix_replaced_by_full_id_before_storing(served, lens):
    app, rec, c = served
    seed(lens)
    rec.on_plan(gfix.plan_doc("drift"))
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": "abcd"}})
    assert st == 200
    assert rec.captures[-1][-1] == PID
    seed(lens, "abcd99999999")                     # now the prefix is ambiguous: the stored full ID still runs
    c.jpost("/api/confirm", {"token": doc["token"]})
    assert rec.started == [["drift", "--", PID]]


def test_ambiguous_prefix_passed_through(served, lens):
    app, rec, c = served
    seed(lens)
    seed(lens, "abcd99999999")
    rec.on_plan(gfix.plan_doc("drift"))
    c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": "abcd"}})
    assert rec.captures[-1][-1] == "abcd"


def test_cost_estimate_or_why_not(served, lens):
    app, rec, c = served
    seed(lens)
    rec.on_plan(gfix.plan_doc("drift"))
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}})
    assert doc["cost"] == "no estimate: mll-cost not loaded"
    rec.on_plan(gfix.plan_doc("drift", plugins={"cost": {"priced": False, "usd": None,
                                                         "why_unpriced": "no usable price table"}}))
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}})
    assert doc["cost"] == "no estimate: no usable price table"
    rec.on_plan(gfix.plan_doc("drift", plugins={"cost": {"priced": True, "usd": [0.01, 0.02], "why_unpriced": None}}))
    st, doc = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}})
    assert doc["cost"] == "estimate: $0.01–$0.02"


def test_confirm_while_busy_keeps_the_token(served, lens):
    app, rec, c = served
    st, doc = drift_plan(served, lens)
    rec.hold = True
    c.jpost("/api/run", {"path": ["list"], "values": {}})
    st, r = c.jpost("/api/confirm", {"token": doc["token"]})
    assert st == 409 and "a job is running" in r["error"]
    rec.release()
    rec.hold = False
    assert c.jpost("/api/confirm", {"token": doc["token"]})[0] == 200
