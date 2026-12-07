# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.32.0 (core): warnings in plain words without their codes, ticks bound
to the warning's text (`ack`), a ticked warning runs from the same button: with Plan first off the re-plan runs when
every warning is ticked as shown; with Plan first on `expect_plan` names the plan the person saw (`plan_digest`)."""
import pytest

import gfix
from test_v0260 import PID, drift, seed, unknown_doc

from mll_gui import flows


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def test_g1_texts_carry_no_code_and_say_what_to_do():
    for k, t in flows.WARNING_TEXT.items():
        assert not t.startswith(("W1", "W2", "W3", "W4", "W5")), k
    w3 = flows.WARNING_TEXT["W3"].format(origin="https://h.example:443/v1")
    assert w3 == ("ModelLens does not know this host. Your API key will be sent to https://h.example:443/v1. "
                  "Continue only if you trust it.")
    assert "unknown host" not in flows.WARNING_TEXT["W3u"] and "Continue only if you trust it" in flows.WARNING_TEXT["W3u"]


def test_g1_each_warning_has_a_text_bound_ack(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, unknown_doc())
    assert st == 409
    w = d["warnings"][0]
    assert w["id"] == "W3" and w["ack"] == flows.ack_of("W3", w["text"]) and w["ack"].startswith("W3:")
    assert flows.ack_of("W3", w["text"] + "x") != w["ack"]
    assert "W3" not in d["error"] and d["error"] == "tick the warning first"
    assert isinstance(d["plan_digest"], str) and len(d["plan_digest"]) == 64


def test_g1_refusal_plural():
    assert flows.tick_first(1) == "tick the warning first"
    assert flows.tick_first(2) == "tick each warning first"


def test_g2_plan_first_off_ticked_warning_runs_in_one_press(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, unknown_doc(), skip_plan=True)
    assert st == 409 and rec.started == []
    st, d = drift(c, rec, lens, unknown_doc(), skip_plan=True, acks=[d["warnings"][0]["ack"]])
    assert st == 200, d
    assert d["ran"] is True and rec.started == [["drift", "--", PID]]


def test_g2_a_changed_warning_stops_again(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, unknown_doc(), skip_plan=True)
    old = d["warnings"][0]["ack"]
    doc = unknown_doc()
    doc["targets"][0]["host_class"] = "unknown"                 # same id W3, another text
    st, d = drift(c, rec, lens, doc, skip_plan=True, acks=[old])
    assert st == 409 and d["warnings"][0]["ack"] != old and rec.started == []


def test_g2_an_id_ack_still_stops_at_the_plan(served, lens):
    app, rec, c = served                                       # 0.26.0's rule for an ack that names no text
    st, d = drift(c, rec, lens, unknown_doc(), skip_plan=True, acks=["W3"])
    assert st == 200 and d["ran"] is False and rec.started == []


def test_g2_a_ticked_big_plan_still_stops_without_expect(served, lens):
    app, rec, c = served
    doc = unknown_doc()
    doc["targets"][0]["stages"][0]["requests_max"] = 150
    doc["targets"][0]["requests_max"] = 150
    st, d = drift(c, rec, lens, doc, skip_plan=True)
    st, d = drift(c, rec, lens, doc, skip_plan=True, acks=[d["warnings"][0]["ack"]])
    assert st == 200 and d["ran"] is False and "150" in d["stopped"] and rec.started == []


def test_g3_plan_first_on_ticked_then_run_the_plan_seen(served, lens):
    app, rec, c = served
    doc = unknown_doc()
    doc["targets"][0]["stages"][0]["requests_max"] = 150       # big: runs only because the person saw this plan
    doc["targets"][0]["requests_max"] = 150
    st, d = drift(c, rec, lens, doc)
    assert st == 409
    st, r = drift(c, rec, lens, doc, skip_plan=True, acks=[d["warnings"][0]["ack"]], expect_plan=d["plan_digest"])
    assert st == 200, r
    assert r["ran"] is True and rec.started == [["drift", "--", PID]]


def test_g3_expect_plan_that_differs_stops(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, unknown_doc())
    st, r = drift(c, rec, lens, unknown_doc(), skip_plan=True, acks=[d["warnings"][0]["ack"]], expect_plan="0" * 64)
    assert st == 200 and r["ran"] is False and "changed" in r["stopped"] and r["token"] and rec.started == []


@pytest.mark.parametrize("body", [{"expect_plan": "0" * 64}, {"skip_plan": True, "expect_plan": 5},
                                  {"skip_plan": True, "expect_plan": "zz"}])
def test_g3_expect_plan_shape(served, lens, body):
    app, rec, c = served
    st, d = drift(c, rec, lens, **body)
    assert st == 400 and rec.started == []


def test_g2_list_plan_ticked_runs(served, lens):
    app, rec, c = served
    body = {"path": ["probe"], "values": {}, "skip_plan": True, "targets_text": "https://api.example.com/v1 m\n"}
    rec.on_plan(gfix.plan_doc("probe"))
    st, d = c.jpost("/api/plan", body)
    assert st == 409 and d["error"] == "tick the warning first" and d["warnings"][0]["ack"].startswith("W3:")
    st, d = c.jpost("/api/plan", {**body, "acks": [d["warnings"][0]["ack"]]})
    assert st == 200, d
    assert d["ran"] is True and len(rec.started) == 1


def test_g1_plan_reply_carries_the_digest(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens)
    assert st == 200 and d["plan_digest"] == flows.plan_digest(d["plan"])
