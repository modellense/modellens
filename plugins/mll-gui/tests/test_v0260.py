# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.26.0: `skip_plan` plans and confirms in one call through the same checks and stops at the
plan on any warning or refused confirm; removal never skips; `--no-plan-step` / MODELLENS_GUI_NO_PLAN_STEP=1 start with
Plan first off (only the page's default: the server's stop rules are the same either way)."""
import pytest
from click.testing import CliRunner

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
                      [Evidence(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
                                source="endpoint:sampling_check")])
    p.id = pid
    return lens.store.save(p)


def unknown_doc():
    d = gfix.plan_doc("drift")
    d["targets"][0]["credentials"] = {"sent": None, "reason": "unknown"}
    d["targets"][0]["stages"][0]["credentials"] = "unknown"
    return d


def drift(c, rec, lens, doc=None, **body):
    seed(lens)
    rec.on_plan(doc or gfix.plan_doc("drift"))
    return c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}, **body})


def test_skip_plan_runs_a_clean_plan_in_one_call(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, skip_plan=True)
    assert st == 200, d
    assert d["ran"] is True and d["job"] and d["cmdline"] == f"mll drift -- {PID}"
    assert d["plan"]["command"] == "drift"                       # the plan comes back too (logged in the console)
    assert rec.started == [["drift", "--", PID]]
    plans = [a for a in rec.captures if "--plan-only" in a]
    assert len(plans) == 2                                       # planned, then re-planned by confirm (same checks)
    st, r = c.jpost("/api/confirm", {"token": d["token"]})       # the token is spent
    assert st == 409 and len(rec.started) == 1


def test_without_skip_plan_nothing_runs(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens)
    assert st == 200 and "ran" not in d and rec.started == []
    st, d = drift(c, rec, lens, skip_plan=False)
    assert st == 200 and "ran" not in d and rec.started == []


@pytest.mark.parametrize("bad", ["yes", 1, None, [], "true"])
def test_skip_plan_must_be_a_bool(served, lens, bad):
    app, rec, c = served
    st, d = drift(c, rec, lens, skip_plan=bad)
    assert st == 400 and rec.started == []


def test_a_warning_stops_at_the_plan_even_acked(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, unknown_doc(), skip_plan=True)
    assert st == 409 and d["warnings"] and rec.started == []     # not acked: today's refusal, nothing run
    st, d = drift(c, rec, lens, unknown_doc(), skip_plan=True, acks=["W3"])
    assert st == 200, d
    assert d["ran"] is False and "warning" in d["stopped"] and rec.started == []
    st, r = c.jpost("/api/confirm", {"token": d["token"]})       # the token is kept: Run works after a look
    assert st == 200 and rec.started == [["drift", "--", PID]]


def test_busy_runner_stops_with_the_token_kept(served, lens):
    app, rec, c = served
    rec.hold = True
    c.jpost("/api/run", {"path": ["list"], "values": {}})
    st, d = drift(c, rec, lens, skip_plan=True)
    assert st == 200, d
    assert d["ran"] is False and "job" in d["stopped"] and len(rec.started) == 1
    rec.release()
    st, r = c.jpost("/api/confirm", {"token": d["token"]})
    assert st == 200 and rec.started[-1] == ["drift", "--", PID]


def test_a_plan_that_changes_at_confirm_drops_the_token(served, lens):
    app, rec, c = served
    seed(lens)
    calls = {"n": 0}

    def first(args):
        calls["n"] += 1
        return calls["n"] == 1
    rec.on_plan(gfix.plan_doc("drift", host="other.example.com"))      # the re-plan at confirm
    rec.on_plan(gfix.plan_doc("drift"), when=first)                      # the first plan (newest rule first)
    st, d = c.jpost("/api/plan", {"path": ["drift"], "values": {"pid": PID}, "skip_plan": True})
    assert st == 200, d
    assert d["ran"] is False and "changed" in d["stopped"] and rec.started == []
    assert "token" not in d


def test_list_plan_skip_runs_and_stops_the_same(served, lens):
    app, rec, c = served
    body = {"path": ["probe"], "values": {}, "skip_plan": True}
    rec.on_plan(gfix.plan_doc("probe", host="api.anthropic.com", path="/v1"))      # a known origin: no warning
    st, d = c.jpost("/api/plan", {**body, "targets_text": "https://api.anthropic.com/v1 m\n"})
    assert st == 200, d
    assert d["warnings"] == [] and d["ran"] is True and len(rec.started) == 1
    rec.on_plan(gfix.plan_doc("probe"))                                         # api.example.com: W3 for lists
    st, d = c.jpost("/api/plan", {**body, "targets_text": "https://api.example.com/v1 m\n", "acks": ["W3"]})
    assert st == 200, d
    assert d["warnings"] and d["ran"] is False and len(rec.started) == 1


def test_removal_takes_no_skip_plan(served, lens):
    app, rec, c = served
    seed(lens)
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [PID]}, "skip_plan": True})
    assert st == 400 and rec.started == []


def test_apply_paths_still_refused_with_skip_plan(served, lens):
    app, rec, c = served
    seed(lens)
    for path, values in ((["modify"], {"apply": True}), (["edit-search"], {"apply": True}), (["directions"], {})):
        st, d = c.jpost("/api/plan", {"path": path, "values": values, "skip_plan": True})
        assert st in (403, 404, 409) and "token" not in d, (path, d)
    assert rec.started == []


def test_chat_plan_skip_opens_the_session(served, lens):
    app, rec, c = served
    seed(lens)
    rec.on_plan(gfix.plan_doc("chat", stages=[{"name": "chat", "requests_min": 1, "requests_max": 5,
                                               "max_output_tokens": 64, "n": 1, "credentials": "key"}]))
    st, d = c.jpost("/api/chat/plan", {"model_id": PID, "settings": {"max_tokens": 64, "max_requests": 5},
                                       "skip_plan": True})
    assert st == 200, d
    assert d["ran"] is True and d["session"] and d["plan"]["command"] == "chat"
    st, r = c.jpost("/api/chat/confirm", {"token": d["token"]})
    assert st == 409                                             # spent by the one call


def test_chat_plan_skip_must_be_a_bool(served, lens):
    app, rec, c = served
    seed(lens)
    st, d = c.jpost("/api/chat/plan", {"model_id": PID, "settings": {"max_requests": 5}, "skip_plan": "1"})
    assert st == 400


# ---------------------------------------------------------------- D6: the server's default for the page

def test_start_and_status_say_plan_first(served, lens):
    app, rec, c = served
    st, d = c.jget("/api/status")
    assert st == 200 and d["plan_first"] is True
    rec.on(lambda a: a[:1] == ["doctor"], out="ok\n")
    st, d = c.jget("/api/start")
    assert st == 200 and d["plan_first"] is True


def test_app_plan_first_off(lens):
    rec = gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec, plan_first=False)
    try:
        assert c.jget("/api/status")[1]["plan_first"] is False
    finally:
        gfix.stop(srv)


@pytest.mark.parametrize("env,flag,want", [({}, False, True), ({"MODELLENS_GUI_NO_PLAN_STEP": "1"}, False, False),
                                           ({"MODELLENS_GUI_NO_PLAN_STEP": "0"}, False, True),
                                           ({"MODELLENS_GUI_NO_PLAN_STEP": "true"}, False, True),
                                           ({}, True, False)])
def test_flag_and_env_set_the_default(monkeypatch, env, flag, want):
    import mll_gui
    from mll_gui import server
    monkeypatch.delenv("MODELLENS_GUI_NO_PLAN_STEP", raising=False)
    seen = {}

    def fake_run(lens, port, open_browser, **kw):
        seen.update(kw)
        return 0
    monkeypatch.setattr(server, "run", fake_run)
    args = ["--no-plan-step"] if flag else []
    r = CliRunner().invoke(mll_gui.gui_command(), args, env=env, obj=object())
    assert r.exit_code == 0, r.output
    assert seen["plan_first"] is want


def test_startup_line_only_when_off():
    from mll_gui import server
    assert server.plan_first_line(True) is None
    line = server.plan_first_line(False)
    assert line.startswith("plan first: off") and "warning" in line


# ---------------------------------------------------------------- review m1, m3: more stops at the plan

def _stage(lo, hi):
    return [{"name": "s", "requests_min": lo, "requests_max": hi, "max_output_tokens": 1, "n": 1, "credentials": "key"}]


@pytest.mark.parametrize("doc,why", [
    (gfix.plan_doc("drift", stages=_stage(1, None)), "unbounded"),
    (gfix.plan_doc("drift", stages=_stage(10, 100)), "100"),
])
def test_unbounded_or_large_plans_stop(served, lens, doc, why):
    app, rec, c = served
    st, d = drift(c, rec, lens, doc, skip_plan=True)
    assert st == 200, d
    assert d["ran"] is False and why in d["stopped"] and d["token"] and rec.started == []


def test_just_under_large_runs(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, gfix.plan_doc("drift", stages=_stage(10, 99)), skip_plan=True)
    assert st == 200 and d["ran"] is True


def test_two_credential_origins_stop(served, lens):
    app, rec, c = served
    doc = gfix.plan_doc("drift")
    other = gfix.plan_doc("drift", host="other.example.com")["targets"][0]
    doc["targets"].append(other)
    st, d = drift(c, rec, lens, doc, skip_plan=True)
    assert st == 200, d
    assert d["ran"] is False and "origin" in d["stopped"] and rec.started == []


def test_chat_skip_stops_while_a_session_is_open(served, lens):
    app, rec, c = served
    seed(lens)
    rec.on_plan(gfix.plan_doc("chat", stages=_stage(1, 5)))
    body = {"model_id": PID, "settings": {"max_tokens": 64, "max_requests": 5}, "skip_plan": True}
    st, first = c.jpost("/api/chat/plan", body)
    assert st == 200 and first["ran"] is True
    st, d = c.jpost("/api/chat/plan", body)
    assert st == 200 and d["ran"] is False and "session" in d["stopped"] and d["token"]
    assert app.chat.session.token == first["session"]                # the open session is untouched
