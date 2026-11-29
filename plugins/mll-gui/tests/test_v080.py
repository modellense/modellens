# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.8.0 (plan v0.36.0 §4, AT8): the Chat tab's server side: plan → confirm → a server-side session, sends
through a message file (never argv), the re-check before every send, the session's end rules, and the allow-list."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import gfix
from mll_gui import chatflows

PID = "abcdef012345"
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def seed(lens, pid=PID, location="https://api.example.com/v1", sampling=True):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    ev = [Evidence(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
                   source="endpoint:sampling_check")] if sampling else \
        [Evidence(field="deployment.auth", value="required (bearer)", confidence=0.8, source="keyless:auth")]
    p = build_profile(Target(kind="endpoint", location=location, model_hint="m", api_style="openai"), ev)
    p.id = pid
    return lens.store.save(p)


def chat_plan_doc(max_requests=5):
    return gfix.plan_doc("chat", stages=[{"name": "chat", "requests_min": 1, "requests_max": max_requests,
                                          "max_output_tokens": 64, "n": 1, "credentials": "key"}])


def replies(rec, requests=1):
    n = {"i": 0}

    def doc(job):                     # as the core does: the history's session continues, else a new one
        n["i"] += 1
        hist = next(a.split("=", 1)[1] for a in job.args if a.startswith("--history="))
        lines = [json.loads(x) for x in Path(hist).read_text().splitlines()]
        return {"model_id": PID, "session": lines[0]["session"] if lines else "0123456789ab",
                "reply": f"echo {n['i']}: x", "finish_reason": "stop", "requests": requests}
    rec.job_doc = doc


def open_session(served, lens, settings=None):
    app, rec, c = served
    seed(lens)
    s = {"max_tokens": 64, "max_requests": 5, **(settings or {})}
    rec.on_plan(chat_plan_doc(s["max_requests"]))
    st, doc = c.jpost("/api/chat/plan", {"model_id": PID, "settings": s})
    assert st == 200, doc
    st, opened = c.jpost("/api/chat/confirm", {"token": doc["token"]})
    assert st == 200, opened
    return doc, opened


def wait(c, job):
    st, d = c.jget(f"/api/jobs/{job}?since=0&wait=5")
    assert st == 200 and d["done"], d
    return d


def test_plan_confirm_two_sends_no_text_on_argv(served, lens):
    app, rec, c = served
    replies(rec)
    plan, opened = open_session(served, lens, {"system": "be brief", "temperature": 0.5})
    assert plan["cmdline"].startswith("mll chat") and "--plan-only" in rec.captures[0]
    assert "be brief" not in json.dumps(rec.captures)                  # the system prompt never on argv
    assert opened["remaining"] == 5 and len(opened["session"]) >= 40
    texts = ["first secret-ish message", "second message"]
    for i, t in enumerate(texts):
        st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": t})
        assert st == 200, r
        d = wait(c, r["job"])
        assert d["result"]["reply"] == f"echo {i + 1}: x" and d["chat"]["remaining"] == 4 - i
        assert opened["session"] not in json.dumps(d)                    # never in a GET reply
    for args in rec.started:
        assert args[0] == "chat" and args[-2:] == ["--", PID] and "--json" in args
        assert any(a.startswith("--message-file=") for a in args) and any(a.startswith("--history=") for a in args)
        assert "--temperature=0.5" in args and not any(t in " ".join(args) for t in texts)
        assert not any(a.startswith(("--outfile", "--no-log", "--system")) for a in args)
    assert "--max-requests=5" in rec.started[0] and "--max-requests=4" in rec.started[1]
    sess = app.chat.session
    lines = [json.loads(x) for x in Path(sess.path).read_text().splitlines()]
    assert [e["role"] for e in lines] == ["system", "user", "assistant", "user", "assistant"]
    assert len({e["session"] for e in lines}) == 1 and lines[1]["text"] == texts[0]
    assert oct(os.stat(sess.path).st_mode & 0o777) == "0o600"
    msg_files = [a.split("=", 1)[1] for args in rec.started for a in args if a.startswith("--message-file=")]
    assert msg_files and not any(os.path.exists(f) for f in msg_files)      # removed after each run


def test_send_without_a_valid_session_is_403(served, lens):
    app, rec, c = served
    replies(rec)
    st, r = c.jpost("/api/chat/send", {"session": "nope", "text": "hi"})
    assert st == 403
    open_session(served, lens)
    st, r = c.jpost("/api/chat/send", {"session": "x" * 43, "text": "hi"})
    assert st == 403 and rec.started == []


def test_past_max_requests_refused_before_any_subprocess(served, lens):
    app, rec, c = served
    replies(rec, requests=2)
    _, opened = open_session(served, lens, {"max_requests": 2})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "a"})
    d = wait(c, r["job"])
    assert d["chat"]["remaining"] == 0 and d["chat"]["ended"]
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "b"})
    assert st == 403 and len(rec.started) == 1


def test_past_60_minutes_refused_before_any_subprocess(served, lens):
    app, rec, c = served
    replies(rec)
    _, opened = open_session(served, lens)
    base = app.chat.clock()
    app.chat.session.last = base                      # not idle
    app.chat.clock = lambda: base + chatflows.TOTAL_TTL + 1
    app.chat.session.last = base + chatflows.TOTAL_TTL
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "a"})
    assert st == 409 and "60 minutes" in r["error"] and rec.started == [] and app.chat.session is None


def test_idle_15_minutes_ends_the_session(served, lens):
    app, rec, c = served
    replies(rec)
    _, opened = open_session(served, lens)
    base = app.chat.clock()
    app.chat.clock = lambda: base + chatflows.IDLE_TTL + 1
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "a"})
    assert st == 409 and "idle" in r["error"] and rec.started == []


def test_profile_reprobed_to_another_host_refused_before_any_subprocess(served, lens):
    app, rec, c = served
    replies(rec)
    _, opened = open_session(served, lens)
    p = lens.store.get(PID)
    p.target.location = "https://elsewhere.example.net/v1"
    lens.store.save(p)
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "a"})
    assert st == 409 and "profile changed" in r["error"] and rec.started == []
    path = r.get("ended")
    assert path and app.chat.session is None


def test_confirm_refused_when_the_plan_changed(served, lens):
    app, rec, c = served
    seed(lens)
    rec.on_plan(chat_plan_doc(5))
    st, doc = c.jpost("/api/chat/plan", {"model_id": PID, "settings": {"max_requests": 5}})
    rec.on_plan(gfix.plan_doc("chat", host="other.example.org", stages=chat_plan_doc(5)["targets"][0]["stages"]))
    st, r = c.jpost("/api/chat/confirm", {"token": doc["token"]})
    assert st == 409 and "plan changed" in r["error"] and app.chat.session is None


def test_stop_and_new_session_end_the_old_one(served, lens):
    app, rec, c = served
    replies(rec)
    _, first = open_session(served, lens)
    path = app.chat.session.path
    _, second = open_session(served, lens)
    assert not os.path.exists(path) and first["session"] != second["session"]
    assert c.jpost("/api/chat/send", {"session": first["session"], "text": "a"})[0] == 403
    st, r = c.jpost("/api/chat/stop", {"session": second["session"]})
    assert st == 200 and app.chat.session is None


@pytest.mark.parametrize("settings", [{"max_tokens": 0}, {"max_requests": 1001}, {"temperature": 3},
                                      {"system": "a\x00b"}, {"outfile": "/tmp/x"}, {"max_tokens": True}])
def test_settings_checked(served, lens, settings):
    app, rec, c = served
    seed(lens)
    st, r = c.jpost("/api/chat/plan", {"model_id": PID, "settings": settings})
    assert st == 400 and rec.captures == []


def test_send_text_checked(served, lens):
    app, rec, c = served
    replies(rec)
    _, opened = open_session(served, lens)
    for bad in ("", "   ", "a\x00b", "x" * (chatflows.TEXT_MAX + 1)):
        st, _ = c.jpost("/api/chat/send", {"session": opened["session"], "text": bad})
        assert st in (400, 413)
    assert rec.started == []


def test_allow_list_refuses_chat_everywhere_else(served, lens):
    app, rec, c = served
    seed(lens)
    for route in ("/api/run", "/api/plan"):
        st, r = c.jpost(route, {"path": ["chat"], "values": {"pid": PID, "message": "hi"}})
        assert st == 403 and "Chat tab" in r["error"]
    st, tree = c.jget("/api/tree")
    form = next(f for g in tree["groups"] for f in g["commands"] if f["path"] == ["chat"])
    assert form["excluded"] and form["fields"] == []          # Advanced and the palette show it disabled
    assert rec.captures == [] and rec.started == []


def test_get_on_chat_routes_is_405(served):
    app, rec, c = served
    st, _, _ = c.get("/api/chat/send")
    assert st == 405


# ---------------------------------------------------------------- the real thing: stub server, real `mll chat`
@pytest.mark.quiet
def test_real_chat_two_messages_one_session_in_the_log(tmp_path):
    from mll_gui import jobs, server
    from modellens.plugin_api import ModelLens
    srv = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "test_server.py"), "--backend", "stub", "--mode",
                            "chat-echo"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        line = srv.stdout.readline()
        port = int(line.split()[1])
        home, db = tmp_path / "home", tmp_path / "cat.db"
        env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
        env.update({"MODELLENS_HOME": str(home), "MODELLENS_DB": str(db), "MODELLENS_OUTPUT": str(tmp_path / "out")})
        subprocess.run([sys.executable, "-m", "modellens.cli", "probe", f"http://127.0.0.1:{port}/v1", "--model",
                        "qwen2.5-0.5b-instruct", "--no-guardrails", "-q"], env=env, cwd=tmp_path,
                       check=True, timeout=120, capture_output=True)
        lens = ModelLens(db, tmp_path / "out")
        try:
            (row,) = lens.store.list()
            pid = row["id"]
            runner = jobs.Runner(env=env, cwd=str(tmp_path))
            app, hsrv, c = gfix.serve(lens, runner)
            try:
                st, plan = c.jpost("/api/chat/plan", {"model_id": pid,
                                                      "settings": {"system": "sys", "max_requests": 4}})
                assert st == 200, plan
                assert plan["plan"]["targets"][0]["stages"][0]["requests_max"] == 4
                st, opened = c.jpost("/api/chat/confirm", {"token": plan["token"]})
                assert st == 200, opened
                got = []
                for t in ("hello", "again"):
                    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": t})
                    assert st == 200, r
                    end = None
                    for _ in range(10):                      # long-polls (each waits up to 25 s), never a sleep
                        s2, d = c.jget(f"/api/jobs/{r['job']}?since=0&wait=25")
                        if d["done"]:
                            end = d
                            break
                    assert end and end["exit"] == 0, end
                    assert t not in " ".join(runner.get(r["job"]).args)
                    got.append(end["result"]["reply"])
                assert got == ["echo 1: hello", "echo 2: again"]
            finally:
                gfix.stop(hsrv)
                app.chat.close()
        finally:
            lens.close()
        logs = list((home / "chat").iterdir())
        assert len(logs) == 1
        entries = [json.loads(x) for x in logs[0].read_text().splitlines()]
        assert [e["role"] for e in entries] == ["system", "user", "assistant", "user", "assistant"]
        assert len({e["session"] for e in entries}) == 1
    finally:
        srv.terminate()
        srv.wait(10)
