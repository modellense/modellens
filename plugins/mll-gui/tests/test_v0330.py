# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.33.0 (core 0.52.0 train; plan; owner report 2026-12-07): a list of bare URLs
plans (each line without MODEL is the keyless check of its host), a bad line is named in plain words before any file or
subprocess, a CLI refusal on the list becomes "Line N: …" without usage text, and the plan says which hosts get the key."""
import copy

import pytest

import gfix
from mll_gui import flows
from test_v070 import list_capture, plan_list, targets_files

OWNER_35 = [f"https://api{i}.example.com/v1" + ("/" if i % 7 == 0 else "") for i in range(35)]


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def url_only_doc(n, keyed=()):
    """A list plan as core 0.52.0 writes it: parts without MODEL send no key (`keyless check: no MODEL on line N`)."""
    base = gfix.plan_doc("probe", host_class="public", sent=False)
    t0 = base["targets"][0]
    base["targets"] = []
    for i in range(n):
        t = copy.deepcopy(t0)
        t["part"] = [i + 1, n]
        t["model"] = None
        t["credentials"] = {"sent": False, "reason": f"keyless check: no MODEL on line {i + 1}"}
        base["targets"].append(t)
    for i, host in keyed:
        base["targets"][i]["credentials"] = {"sent": True, "scheme": "https", "host": host, "port": 443,
                                             "path_prefix": "/v1", "header": "authorization: bearer"}
        base["targets"][i]["model"] = "m"
    return base


def test_35_url_only_lines_plan_with_a_key_set_no_warning_no_422(served):
    app, rec, c = served
    rec.on_plan(url_only_doc(35), when=list_capture)
    st, doc = plan_list(c, text="\n".join(OWNER_35) + "\n", values={})
    assert st == 200, doc
    assert doc["token"] and doc["warnings"] == []
    assert doc["key_hosts"] == [] and doc["keyless_parts"] == 35
    assert len(targets_files(rec)) == 1


def test_mixed_list_warns_only_for_the_keyed_host(served):
    app, rec, c = served
    rec.on_plan(url_only_doc(3, keyed=[(1, "keyed.example.org")]), when=list_capture)
    text = "https://a.example.com/v1\nhttps://keyed.example.org/v1 m\n# c\n\nhttps://b.example.com/v1/\n"
    st, doc = plan_list(c, text=text, values={})
    assert st == 409, doc
    assert len(doc["warnings"]) == 1 and "keyed.example.org" in doc["warnings"][0]["text"]
    assert doc["key_hosts"] == ["https://keyed.example.org:443"] and doc["keyless_parts"] == 2


@pytest.mark.parametrize("text, msg", [
    ("https://a.example.com/v1\nhttps://b.example.com/v1\nhttps://c.example.com/v1 m extra\n",
     "Line 3: expected `URL|NAME` or `URL|NAME MODEL`, got 3 fields"),
    ("https://a.example.com/v1 m\nftp://b.example.com/v1\n", "Line 2: "),
    ("http://127.0.0.1:99999/v1\n", "Line 1: "),
])
def test_bad_line_400_in_plain_words_before_any_file_or_subprocess(served, text, msg):
    app, rec, c = served
    st, doc = plan_list(c, text=text, values={})
    assert st == 400 and doc["error"].startswith(msg), doc
    assert "Usage:" not in doc["error"] and "--targets" not in doc["error"]
    assert targets_files(rec) == [] and not any(list_capture(a) for a in rec.captures)


@pytest.mark.parametrize("err, msg", [
    ("Usage: mll probe [OPTIONS] URL|NAME\nTry 'mll probe --help' for help.\n\n"
     "Error: --targets line 2: not a URL or known endpoint: nosuch\n", "Line 2: not a URL or known endpoint: nosuch"),
    ("Error: --targets lines 1 and 3 name the same target (https://a.example.com/v1)\n",
     "Lines 1 and 3 name the same target (https://a.example.com/v1)"),
    ("Error: --targets: line 1: missing MODEL (each line is `URL|NAME MODEL`)\n", "Line 1: missing MODEL"),
])
def test_cli_refusal_on_the_list_becomes_a_plain_400(served, err, msg):
    app, rec, c = served
    rec.on(lambda a: "--plan-only" in a and list_capture(a), 2, "", err)
    st, doc = plan_list(c, text="https://a.example.com/v1 m\nnosuch m\n", values={})
    assert st == 400 and doc["error"].startswith(msg), doc
    assert "Usage:" not in doc["error"] and "token" not in doc and targets_files(rec) == []


def test_empty_list_message_names_both_forms(served):
    app, rec, c = served
    st, doc = plan_list(c, text="# only a comment\n\n", values={})
    assert st == 400 and "`URL|NAME` or `URL|NAME MODEL`" in doc["error"]


def test_older_core_without_targets_check_still_maps_the_cli_refusal(served, monkeypatch):
    app, rec, c = served
    monkeypatch.delattr(flows.plugin_api, "targets_check", raising=False)
    rec.on(lambda a: "--plan-only" in a and list_capture(a), 2, "",
           "Error: --targets: line 1: missing MODEL (each line is `URL|NAME MODEL`)\n")
    st, doc = plan_list(c, text="https://a.example.com/v1\n", values={})
    assert st == 400 and doc["error"].startswith("Line 1: missing MODEL"), doc


def test_key_hosts_unknown_credentials_count_as_keyed():
    doc = url_only_doc(2)
    doc["targets"][0]["credentials"] = {"sent": "maybe"}
    out = flows.key_hosts(doc)
    assert out == {"key_hosts": ["an unknown origin (public)"], "keyless_parts": 1}
    assert flows.key_hosts({}) == {"key_hosts": [], "keyless_parts": 0}
