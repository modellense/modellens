# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.25.0 (plan): Models replaces Map and Workbench in the nav, the Map | List
switch in the header, the hint line names v, and no script but the router's redirect lines still uses the old Map/Workbench
ids or routes. The DOM-free side is in tests/js/v0250.test.js."""
import re
from pathlib import Path

from mll_gui import server

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"


def html():
    return (STATIC / "index.html").read_text()


def header():
    return re.search(r'<header id="top">(.*?)</header>', html(), re.S).group(1)


def test_at6_nav_models_replaces_map_and_workbench():
    nav = re.search(r'<nav aria-label="views" class="views">(.*?)</nav>', header(), re.S).group(1)
    assert re.findall(r'\bid="(nav-[a-z]+)"', nav) == ["nav-models", "nav-discover", "nav-monitor"]   # 0.29.0: Monitor (was Proxy)
    assert '<a href="#/models" id="nav-models">Models</a>' in nav
    for gone in ('id="nav-map"', 'id="nav-work"', '>Workbench<', 'href="#/work"', 'href="#/"'):
        assert gone not in html(), gone


def test_at6_switch_after_the_nav_two_radios():
    h = header()
    sw = re.search(r'<div id="models-switch"([^>]*)>(.*?)</div>', h, re.S)
    assert sw, "models-switch"
    attrs, body = sw.group(1), sw.group(2)
    assert 'role="radiogroup"' in attrs and 'aria-label="Models view (v)"' in attrs and 'data-off="true"' in attrs
    radios = re.findall(r'<button type="button" role="radio" id="(ms-[a-z]+)" data-v="([a-z]+)"', body)
    assert radios == [("ms-map", "map"), ("ms-list", "list")]
    assert h.index("</nav>") < h.index('id="models-switch"') < h.index('<div class="hright">')
    css = (STATIC / "app.css").read_text()
    # 0.53.0: no slot is kept: only the right group follows, and it stands at the right edge whatever is before it
    assert re.search(r'#models-switch\[data-off="true"\]\s*\{\s*display:\s*none;\s*\}', css)
    assert re.search(r'header \.hright \{ margin-left: auto;', css)


def test_at6_hint_line_names_v_and_seven_tabs():
    # a model shows at most six tabs (History and Weights never together) and keys.js maps 1-6
    assert "1–6 tabs" in html() and "v map/list" in html() and "1–7 tabs" not in html()


def test_at6_scripts_served_unchanged():
    assert "router.js" in server.SCRIPTS and "workspace.js" in server.SCRIPTS
    for name in ("router.js", "workspace.js"):
        js = (STATIC / name).read_text()
        for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "setTimeout", "setInterval", "requestAnimationFrame", "eval("):
            assert word not in js, (name, word)


OLD_ROUTE = re.compile(r'"#/(?:map|work)(?:/|")|\'#/(?:map|work)(?:/|\')|`#/(?:map|work)(?:/|`)|"nav-(?:map|work)"')


def test_review_m4_no_old_ids_or_routes_outside_the_router_redirects():
    for f in sorted(STATIC.glob("*.js")):
        for n, line in enumerate(f.read_text().splitlines(), 1):
            if not OLD_ROUTE.search(line):
                continue
            assert f.name == "router.js" and "redirect" in line, f"{f.name}:{n}: {line.strip()}"
    assert '"#/"' not in (STATIC / "palette.js").read_text()
