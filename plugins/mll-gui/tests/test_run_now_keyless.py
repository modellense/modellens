# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Run now (Plan first off) and keyless listing reads (plan plan-mll-gui-run-now.md): the
size and no-maximum stops count only what matters, so Update (`free update`) and a keyless drift of an Anthropic-style
profile run in one press; a key, prompts in bulk and sweeps still stop at the plan."""
import copy
import json
import os
import subprocess
import sys

import pytest

import gfix
from test_v0260 import PID, seed

from mll_gui import flows


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def stage(name, lo, hi, tokens=0, credentials="none"):
    return {"name": name, "requests_min": lo, "requests_max": hi, "max_output_tokens": tokens, "n": 1,
            "credentials": credentials}


def doc_of(command, *targets, needs_confirm=False):
    """A plan document in the core's shape: one target per stage list, no credential."""
    doc = gfix.keyless_doc(command=command, stages=targets[0])
    for stages in targets[1:]:
        doc["targets"].append(gfix.keyless_doc(command=command, stages=stages)["targets"][0])
    if needs_confirm is not None:
        doc["needs_confirm"] = needs_confirm
    return doc


# the shapes `mll free update --plan-only --json` and a keyless `mll drift MODEL_ID` printed on 2026-12-22 (core 0.65.0)
CHECK = [stage("free:anonymous-check", 0, 12, 1)]
UPDATE = ([stage("free:openrouter", 13, 252)], [stage("free:hf-router", 1, 1)], [stage("free:deepinfra", 1, 1)],
          [stage("free:sambanova", 1, 1)], CHECK)
PAGED = [stage("models", 1, None), stage("anonymous check", 0, 1, 1)]


def press(c, rec, doc, path=("free", "update"), values=None):
    rec.on_plan(doc)
    return c.jpost("/api/plan", {"path": list(path), "values": values or {}, "skip_plan": True})


def drift(c, rec, lens, doc):
    seed(lens)
    return press(c, rec, doc, ("drift",), {"pid": PID})


def stopped(rec, reply, why):
    st, d = reply
    assert st == 200, d
    assert d["ran"] is False and why in d["stopped"] and d["token"] and rec.started == []


@pytest.mark.parametrize("targets", [UPDATE, (UPDATE[0], CHECK)], ids=["every source", "openrouter only"])
def test_update_runs_in_one_press(served, targets):
    app, rec, c = served
    st, d = press(c, rec, doc_of("free update", *targets))
    assert st == 200, d
    assert d["ran"] is True and rec.started == [["free", "update"]]


def test_a_keyless_drift_with_a_paged_listing_runs_in_one_press(served, lens):
    app, rec, c = served
    st, d = drift(c, rec, lens, doc_of("drift", PAGED))
    assert st == 200, d
    assert d["ran"] is True and rec.started == [["drift", "--", PID]]


@pytest.mark.parametrize("value", [True, None], ids=["true", "missing (older core)"])
def test_the_same_plans_stop_unless_the_core_says_keyless(served, lens, value):
    app, rec, c = served
    stopped(rec, press(c, rec, doc_of("free update", *UPDATE, needs_confirm=value)), "look at it before Run")
    stopped(rec, drift(c, rec, lens, doc_of("drift", PAGED, needs_confirm=value)), "look at it before Run")


@pytest.mark.parametrize("stages,why", [
    ([stage("fingerprint", 9, 802, 8)], "802"),
    ([stage("models", 1, 5), stage("suite", 1, 100, 1)], "100"),
    ([stage("chat", 1, None, 64)], "unbounded"),
], ids=["fingerprint", "prompts beside a listing", "unbounded prompts"])
def test_prompts_in_bulk_still_stop(served, lens, stages, why):
    app, rec, c = served
    stopped(rec, drift(c, rec, lens, doc_of("drift", stages)), why)


def test_other_commands_count_every_request():                     # a plugin may forget to declare its output tokens
    assert "100" in flows.big_plan(doc_of("someplugin send", [stage("s", 1, 100)]))


def with_creds(*creds):
    doc = doc_of("probe", *([[stage("keyless", 1, 3)]] * len(creds)))
    for t, cred in zip(doc["targets"], creds):
        t["credentials"] = cred
    return doc


NO_KEY = {"sent": False, "reason": "no key set"}
NO_MODEL = {"sent": False, "reason": "keyless check: no MODEL on line 2"}
UNKNOWN = {"sent": None, "reason": "unknown"}


def keyed(host):
    return {"sent": True, "scheme": "https", "host": host, "port": 443, "path_prefix": "/v1", "header": "authorization: bearer"}


def test_targets_without_a_key_are_no_credential_origins():
    assert flows.big_plan(with_creds(NO_KEY, NO_MODEL)) is None
    doc = with_creds(keyed("a.example"), NO_KEY)
    del doc["needs_confirm"]                                       # an older core: counted as before
    assert "2 credential origins" in flows.big_plan(doc)
    for creds in ((keyed("a.example"), keyed("b.example")), (keyed("a.example"), UNKNOWN), (keyed("a.example"), None)):
        assert "2 credential origins" in flows.big_plan(with_creds(*creds)), creds


@pytest.mark.parametrize("stages,why", [([stage("models", 1, 1)], "100"), (PAGED, "unbounded")], ids=["size", "no maximum"])
def test_a_keyless_sweep_still_stops(served, lens, stages, why):
    app, rec, c = served
    seed(lens)
    stopped(rec, press(c, rec, doc_of("drift", *([stages] * 100)), ("drift",), {"all_profiles": True}), why)


@pytest.mark.parametrize("key,value", [("max_output_tokens", None), ("max_output_tokens", "0"), ("max_output_tokens", False),
                                       ("credentials", "key"), ("credentials", None)])
def test_a_stage_that_does_not_say_it_is_a_keyless_read_counts(served, lens, key, value):
    app, rec, c = served
    doc = copy.deepcopy(doc_of("drift", [stage("models", 1, 100)]))
    doc["targets"][0]["stages"][0][key] = value
    stopped(rec, drift(c, rec, lens, doc), "100")


def test_the_cores_own_free_update_plan_passes(tmp_path):
    """The real document, so a change of the core's plan shape shows here; plan only, nothing is sent."""
    p = subprocess.run([sys.executable, "-m", "modellens.cli", "free", "update", "--plan-only", "--json"],
                       capture_output=True, text=True, timeout=120,
                       env={**os.environ, "MODELLENS_DB": str(tmp_path / "t.db"), "MODELLENS_HOME": str(tmp_path)})
    assert p.returncode == 0, p.stderr
    doc = json.loads(p.stdout)
    assert doc["command"] == "free update" and doc["needs_confirm"] is False
    assert sum(t["requests_max"] for t in doc["targets"]) >= flows.LARGE_PLAN       # else the exemption is not needed
    assert flows.big_plan(doc) is None


def test_a_keyless_target_list_still_stops_on_size():
    assert "100" in flows.big_plan(doc_of("probe", *([[stage("keyless", 1, 50)]] * 2)))


@pytest.mark.parametrize("odd", ["abc", [], 1.5, float("inf"), True])
def test_an_odd_stage_maximum_is_no_maximum(odd):
    doc = doc_of("drift", [stage("suite", 1, 2, 8)])
    doc["targets"][0]["stages"][0]["requests_max"] = odd
    assert "unbounded" in flows.big_plan(doc)
