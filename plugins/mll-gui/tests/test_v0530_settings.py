# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.53.0 (plan): the Settings panel: its routes over the core's declared plugin
settings, and the header that is the same on every view."""
import json
import re

import gfix
import pytest

import modellens.plugin_api as plugin_api
from mll_gui import flows, server
from modellens import plugin_settings as ps, plugins

STATIC = server.STATIC
SETTINGS = [plugin_api.Setting("loud", "Loud <b>", "switch", False), plugin_api.Setting("times", "Times", "number", 1, min=1, max=5)]


@pytest.fixture
def served(lens, monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    real = plugins.settings_of
    monkeypatch.setattr(plugins, "settings_of", lambda name: SETTINGS if name == "gui" else real(name))
    app, srv, client = gfix.serve(lens, gfix.Recorder())
    yield client
    gfix.stop(srv)


def mine(client):
    st, d = client.jget("/api/settings")
    assert st == 200 and d["available"] is True, d
    return d, next(p for p in d["plugins"] if p["name"] == "gui")


def test_read_set_and_reset(served, tmp_path):
    d, p = mine(served)
    assert d["problem"] is None and [s["key"] for s in p["settings"]] == ["loud", "times"]
    st, r = served.jpost("/api/settings/set", {"plugin": "gui", "key": "times", "value": 4})
    assert (st, r) == (200, {"plugin": "gui", "key": "times", "value": 4})
    assert json.loads((tmp_path / "home" / ps.FILE).read_text())["plugins"] == {"gui": {"times": 4}}
    assert mine(served)[1]["settings"][1]["value"] == 4
    st, r = served.jpost("/api/settings/set", {"plugin": "gui", "key": "times", "reset": True})
    assert st == 200 and r["value"] == 1


@pytest.mark.parametrize("body", [
    {}, {"plugin": "gui", "key": "times"}, {"plugin": "gui", "key": "times", "value": 9}, {"plugin": "gui", "key": "times", "value": "4"},
    {"plugin": "gui", "key": "times", "value": 2, "reset": True}, {"plugin": "gui", "key": "times", "reset": False}, {"plugin": "gui", "key": "x", "value": 1},
    {"plugin": "ghost", "key": "times", "value": 2}, {"plugin": ["gui"], "key": "times", "value": 2}, {"plugin": "gui", "key": "times", "value": 2, "more": 1}])
def test_a_bad_change_is_refused_and_nothing_is_written(served, body, tmp_path):
    st, r = served.jpost("/api/settings/set", body)
    assert st == 400 and r["error"]
    assert not (tmp_path / "home" / ps.FILE).exists()


def test_a_damaged_file_is_named_and_kept(served, tmp_path):
    (tmp_path / "home").mkdir(exist_ok=True)
    f = tmp_path / "home" / ps.FILE
    f.write_text("{")
    d, _ = mine(served)
    assert d["problem"]["path"] == str(f) and "JSON" in d["problem"]["reason"]
    st, r = served.jpost("/api/settings/set", {"plugin": "gui", "key": "times", "value": 4})
    assert st == 400 and "nothing was saved" in r["error"] and f.read_text() == "{"


def test_the_routes_keep_the_servers_rules(served):
    assert served.jget("/api/settings?x=1")[0] == 400
    assert served.jget("/api/settings/set")[0] == 405
    assert "/api/settings/set" in server.POST_ROUTES              # so the Host, Origin, media type and size rules are the shared ones


def test_an_older_core_says_what_it_needs(served, monkeypatch):
    for n in ("plugin_settings_doc", "set_plugin_setting"):
        monkeypatch.delattr(plugin_api, n)
    st, d = served.jget("/api/settings")
    assert st == 200 and d["available"] is False and d["reason"] == flows.SETTINGS_NEED and d["plugins"] == []
    assert served.jpost("/api/settings/set", {"plugin": "gui", "key": "times", "value": 4})[0] == 503


def test_one_header_on_every_view():
    html = (STATIC / "index.html").read_text()
    head, rest = re.search(r'<header id="top">(.*?)</header>(.*)', html, re.S).groups()
    right = head[head.index('<div class="hright">'):]
    assert re.findall(r'\bid="(top-[a-z]+|nav-new|key-set|settings-btn|[a-z-]+-switch)"', right) == ["top-theme", "top-planfirst", "nav-new", "key-set", "settings-btn"]
    btn = re.search(r'<button[^>]*id="settings-btn"[^>]*>(.*?)</button>', right, re.S)
    assert "<svg" in btn[1] and 'aria-label="Settings"' in btn[0] and 'aria-expanded="false"' in btn[0] and 'aria-controls="settings"' in btn[0]
    # Dark and Plan first are in the header and in the panel, each with one name for a screen reader
    for top, panel, name in (("top-theme", "theme-switch", "Dark theme"), ("top-planfirst", "planfirst-switch", "Plan first")):
        for i, part in ((top, right), (panel, rest)):
            assert html.count(f'id="{i}"') == 1
            tag = re.search(rf'<button[^>]*id="{i}"[^>]*>', part)[0]
            assert 'role="switch"' in tag and f'aria-label="{name}"' in tag, tag
    assert 'id="umenu' not in html and "Options" not in html and "<dialog" not in html
    # the panel is a child of body, not of the header (a stacking context of its own, below the sub-tabs and map cards)
    assert re.match(r'\s*<section id="settings"[^>]*role="dialog"[^>]* hidden>', rest)


def test_no_view_adds_its_own_control_at_the_top_right():
    na = (STATIC / "newanalysis.js").read_text()
    assert "switchNode(M.el, { current: currentSkin()" not in na and "skin-switch" not in na


def test_settings_js_is_served_and_builds_text_only():
    assert server.SCRIPTS.index("skins.js") < server.SCRIPTS.index("newanalysis.js") < server.SCRIPTS.index("settings.js") < server.SCRIPTS.index("workspace.js")
    js = (STATIC / "settings.js").read_text()
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "setTimeout", "setInterval", "requestAnimationFrame", "localStorage"):
        assert word not in js, word
