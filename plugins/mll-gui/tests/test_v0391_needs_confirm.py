# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.39.1 (core 0.60.0's check ladder): the plan document's top-level `needs_confirm` stops a one-click run
(Plan first off) at the plan; a missing field (an older core) keeps the earlier behaviour."""
import pytest

import gfix
from test_v0260 import PID, _stage, drift, seed

from mll_gui import flows


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def _doc(value=None, present=True):
    d = gfix.plan_doc("drift")
    if present:
        d["needs_confirm"] = value
    return d


def test_needs_confirm_only_a_literal_true():
    assert flows.needs_confirm({"needs_confirm": True}) == flows.NEEDS_CONFIRM
    for v in (False, None, "true", 1, [], {}):
        assert flows.needs_confirm({"needs_confirm": v}) is None, v
    assert flows.needs_confirm({}) is None and flows.needs_confirm(None) is None


def test_true_stops_run_now_with_the_token_kept(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, _doc(True), skip_plan=True)
    assert st == 200, d
    assert d["ran"] is False and d["stopped"] == flows.NEEDS_CONFIRM and d["token"] and rec.started == []
    st, r = c.jpost("/api/confirm", {"token": d["token"]})          # Run on the plan shown still works
    assert st == 200 and rec.started == [["drift", "--", PID]]


@pytest.mark.parametrize("doc", [_doc(False), _doc(present=False)], ids=["false", "missing (older core)"])
def test_false_or_missing_runs_now_as_before(served, lens, doc):
    app, rec, c = served
    st, d = drift(c, rec, lens, doc, skip_plan=True)
    assert st == 200 and d["ran"] is True and rec.started == [["drift", "--", PID]]


def test_the_plan_seen_runs(served, lens):
    app, rec, c = served                                        # Plan first on: the person saw this plan, Run sends it
    st, d = drift(c, rec, lens, _doc(True))
    assert st == 200 and "token" in d
    st, r = drift(c, rec, lens, _doc(True), skip_plan=True, expect_plan=d["plan_digest"])
    assert st == 200 and r["ran"] is True


def test_chat_run_now_stops_on_true(served, lens):
    app, rec, c = served
    seed(lens)
    doc = gfix.plan_doc("chat", stages=_stage(1, 5))
    doc["needs_confirm"] = True
    rec.on_plan(doc)
    st, d = c.jpost("/api/chat/plan", {"model_id": PID, "settings": {"max_tokens": 64, "max_requests": 5}, "skip_plan": True})
    assert st == 200 and d["ran"] is False and d["stopped"] == flows.NEEDS_CONFIRM and d["token"]
    assert app.chat.session is None
