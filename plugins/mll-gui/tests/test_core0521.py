# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.52.1 (mll-gui unchanged, test only): the Chat tab on a profile first probed without a key.
The GUI's essentials come from the core (`effective_auth_header`, `credential_origin(profile=)`): no key, the core's
reason, stable from plan to confirm and before every send."""
from __future__ import annotations

import pytest

import gfix
from mll_gui import chatflows
from modellens.plugin_api import endpoint

PID = "abcdef0521ab"
REASON = "this profile was first probed without a key"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def seed(lens, keyless=True):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    ev = [Evidence(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
                   source="endpoint:sampling_control"),
          Evidence(field="identity.name", value="m", confidence=0.9, source="endpoint:response.model")]
    if keyless:
        ev += [Evidence(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon"),
               Evidence(field="deployment.auth", value="public listing", confidence=0.8, source="keyless:auth")]
    p = build_profile(Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m",
                             api_style="openai"), ev)
    p.id = PID
    return lens.store.save(p)


def test_essentials_say_no_key_for_a_keyless_profile(lens):
    p = seed(lens)
    ess = chatflows.profile_essentials(p, gfix.KEY)
    assert ess["auth_header"] == endpoint.NO_AUTH
    assert ess["credentials"] == {"sent": False, "reason": REASON}
    keyed = chatflows.profile_essentials(seed(lens, keyless=False), gfix.KEY)
    assert keyed["credentials"]["sent"] is True and keyed["auth_header"] is None


def test_plan_confirm_send_stable_on_a_keyless_profile(served, lens):
    app, rec, c = served
    seed(lens)
    rec.on_plan(gfix.plan_doc("chat", sent=False, reason=REASON,
                              stages=[{"name": "chat", "requests_min": 1, "requests_max": 5, "max_output_tokens": 64,
                                       "n": 1, "credentials": "none"}]))
    rec.job_doc = {"model_id": PID, "session": "0123456789ab", "reply": "echo 1: x", "finish_reason": "stop",
                   "requests": 1}
    st, doc = c.jpost("/api/chat/plan", {"model_id": PID, "settings": {"max_tokens": 64, "max_requests": 5}})
    assert st == 200, doc
    st, opened = c.jpost("/api/chat/confirm", {"token": doc["token"]})
    assert st == 200, opened
    assert app.chat.session.prof_ess["credentials"] == {"sent": False, "reason": REASON}
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "hi"})
    assert st == 200, r
    st, d = c.jget(f"/api/jobs/{r['job']}?since=0&wait=5")
    assert st == 200 and d["done"] and d["result"]["reply"] == "echo 1: x"
