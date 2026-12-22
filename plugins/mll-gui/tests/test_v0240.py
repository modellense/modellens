# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.24.0 (plan): the nav (Discover replaces Special and Endpoints), the
catalogue pane's Special filter, discover.js served and listed (special.js gone), the catalogue pane hidden on Discover
and the In catalogue view's leftovers removed. The DOM-free side is in tests/js/v0240.test.js."""
import re
from pathlib import Path

from mll_gui import server

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"


def html():
    return (STATIC / "index.html").read_text()


def test_at5_nav_discover_replaces_special_and_endpoints():
    nav = re.search(r'<nav aria-label="views" class="views">(.*?)</nav>', html(), re.S).group(1)
    assert re.findall(r'\bid="(nav-[a-z]+)"', nav) == ["nav-models", "nav-discover", "nav-monitor"]   # 0.29.0: Monitor (was Proxy): Prompts in Options; 0.25.0: Models
    assert '<a href="#/discover" id="nav-discover">Discover</a>' in nav
    for gone in ('id="nav-special"', 'id="nav-endpoints"', 'href="#/special"', 'href="#/endpoints"'):
        assert gone not in html(), gone


def test_at5_special_filter_after_family():
    filters = re.search(r'<div class="filters">(.*?)</div>', html(), re.S).group(1)
    ids = re.findall(r'<select id="(f-[a-z]+)"', filters)
    assert ids == ["f-kind", "f-family", "f-special", "f-hostgroup", "f-sort"]   # 0.32.0: the date sort; 0.48.0: Host group
    sel = re.search(r'<select id="f-special">(.*?)</select>', filters, re.S).group(1)
    assert '<option value="">all</option>' in sel and '<option value="*">any special</option>' in sel


def test_at5_discover_js_served_and_listed_special_js_gone():
    assert "discover.js" in server.SCRIPTS and "special.js" not in server.SCRIPTS
    assert "/discover.js" in server.FILES and "/special.js" not in server.FILES
    assert not (STATIC / "special.js").exists()
    s = server.SCRIPTS
    assert s.index("free.js") < s.index("discover.js") < s.index("watchlist.js") < s.index("endpoints.js") < s.index("workspace.js")
    h = html()
    assert '<script src="/discover.js" defer></script>' in h and "/special.js" not in h
    for name in ("discover.js", "specialcat.js"):
        js = (STATIC / name).read_text()
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame", "eval("):
            assert word not in js, (name, word)


def test_at5_catalogue_hidden_on_discover_and_leftovers_gone():
    css = (STATIC / "app.css").read_text()
    assert re.search(r"body\.no-catalogue #catalogue\s*\{\s*display:\s*none;\s*\}", css)
    assert "special-panel" not in css and ".sc-chips" not in css and ".special-cat" not in css
    ws = (STATIC / "workspace.js").read_text()
    assert 'classList.toggle("no-catalogue"' in ws and "M.catalogueKeyOff(a.action" in ws
    for gone in ('r.view === "special"', 'r.view === "endpoints"', 'r.view === "free"', "M.specialHash", "M.special.mount", "nav-special", "nav-endpoints"):
        assert gone not in ws, gone
    sc = (STATIC / "specialcat.js").read_text()
    assert "function mount" not in sc and "M.specialcat" not in sc
