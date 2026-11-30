# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.42.1 (plan): `plugin_api.host_details`, `host_stamp`,
`HOST_REGION_NOTE` — the read-only accessor mll-gui's host views use. Same document as `mll endpoints show --json`, built by
the same hostinfo function; lenient on a profile's stored location (review M2); never raises, never creates a file."""
from __future__ import annotations

import json
import os

import yaml

from modellens import hostinfo, plugin_api
from modellens.hostinfo import store as hstore
from test_v0420_hostinfo import Net, env, invoke, user_endpoints  # noqa: F401 — env is a fixture


def _lookup(env, monkeypatch, *args):
    r = invoke(env["tmp"], "endpoints", "lookup", *args, net=Net(), monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output


def _show(env, target):
    r = invoke(env["tmp"], "endpoints", "show", target, "--json")
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)


def test_at1_same_document_as_endpoints_show_for_name_and_url(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    _lookup(env, monkeypatch, "exapi")
    assert plugin_api.host_details("exapi") == _show(env, "exapi")
    url = "https://api.example.com/v1"
    assert plugin_api.host_details(url) == _show(env, url)
    doc = plugin_api.host_details(url)
    assert doc["endpoint"]["name"] == "exapi" and doc["measured"]["compared"] == "differs"
    assert plugin_api.HOST_REGION_NOTE == hostinfo.REGION_NOTE == doc["note"]


def test_at1_none_for_local_unknown_and_missing(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    assert plugin_api.host_details("exapi") is None              # no store file yet
    assert not (env["home"] / hstore.FILE).exists()
    _lookup(env, monkeypatch, "exapi")
    for loc in ("/models/llama", "./weights", "no-such-endpoint", "https://chat.example.net/v1", "",
                "http://127.0.0.1:11434/v1", None, 12):
        assert plugin_api.host_details(loc) is None, loc
    local = [e.name for e in __import__("modellens.endpoints", fromlist=["load"]).load()[0] if e.local]
    assert local and plugin_api.host_details(local[0]) is None


def test_at1_lenient_location_query_and_user_info(env, monkeypatch):
    """Review M2: a stored location with a query or user info still yields its host (as `mll show`'s host line)."""
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    _lookup(env, monkeypatch, "exapi")
    want = _show(env, "https://api.example.com/v1")
    for loc in ("https://api.example.com/v1?x=1", "https://user:pw@api.example.com/v1", "https://api.example.com/v1#f"):
        got = plugin_api.host_details(loc)
        assert got is not None and got["host"] == "api.example.com" and got["details"] == want["details"], loc


def test_at1_broken_overlay_no_exception(env, monkeypatch):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    _lookup(env, monkeypatch, "exapi")
    (env["home"] / "endpoints.yaml").write_text("version: 1\nendpoints: [ {name: 'BAD NAME'} ]\n")
    got = plugin_api.host_details("https://api.example.com/v1")      # shipped entries still used; the host's row read
    assert got is not None and got["host"] == "api.example.com" and got["endpoint"] is None
    assert plugin_api.host_details("exapi") is None                  # the user entry is gone with the broken file


def test_at1_damaged_store_is_none(env, monkeypatch):
    (env["home"] / hstore.FILE).write_bytes(b"not a database at all" * 20)
    assert plugin_api.host_details("https://api.example.com/v1") is None


def test_at1_host_stamp_changes_and_creates_nothing(env, monkeypatch):
    files = lambda: sorted(os.listdir(env["home"]))    # noqa: E731
    before = files()
    s0 = plugin_api.host_stamp()
    assert files() == before and all(v is None for _, v in s0)
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"))
    s1 = plugin_api.host_stamp()
    assert s1 != s0
    _lookup(env, monkeypatch, "exapi")
    s2 = plugin_api.host_stamp()
    assert s2 != s1
    doc = yaml.safe_load((env["home"] / "endpoints.yaml").read_text())
    doc["endpoints"][0]["region"] = "Singapore"
    (env["home"] / "endpoints.yaml").write_text(yaml.safe_dump(doc) + "\n# edited\n")
    assert plugin_api.host_stamp() != s2
    names = [n for n, _ in plugin_api.host_stamp()]
    assert names == ["hostinfo.sqlite", "hostinfo.sqlite-wal", "hostinfo.sqlite-journal", "endpoints.yaml"]


def test_m3_url_prefers_the_exact_base_url_entry(env, monkeypatch):
    """Review m3: two entries on one host; a URL matches the entry with its exact base URL, not the first one."""
    user_endpoints(env["home"], ("exa", "https://api.example.com/v1", "US"),
                   ("exb", "https://api.example.com/other", "Singapore"))
    _lookup(env, monkeypatch, "exa")
    assert plugin_api.host_details("https://api.example.com/other")["endpoint"]["name"] == "exb"
    assert _show(env, "https://api.example.com/other")["endpoint"]["name"] == "exb"
    assert plugin_api.host_details("https://api.example.com/v1/")["endpoint"]["name"] == "exa"
