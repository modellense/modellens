# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.6.0 (plan mll-gui v0.6.0): the static side of the command palette and the collapsible
panes (AT0, AT3, AT4), and the F1 field source (AT7; the G7 parametrize in test_v042 carries the field check). The
behaviour itself is in tests/js/v060.test.js (node)."""
import re
from pathlib import Path

from mll_gui import introspect, server

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"


def index():
    return (STATIC / "index.html").read_text()


def css():
    return re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(), flags=re.S)


# ---------------------------------------------------------------------------------------------- AT0/AT3 palette.js
def test_palette_script_allow_listed_before_workspace():
    assert "palette.js" in server.SCRIPTS
    # 0.12.0: contextmenu.js and map.js (A1, A2) sit between; palette.js still loads before workspace.js, which is last
    assert server.SCRIPTS.index("palette.js") < server.SCRIPTS.index("workspace.js") == len(server.SCRIPTS) - 1
    assert server.FILES["/palette.js"] == ("palette.js", "text/javascript; charset=utf-8")
    assert '<script src="/palette.js" defer></script>' in index()


def test_palette_script_served_under_the_csp(gui):
    st, hs, body = gui.get("/palette.js")
    assert st == 200 and body == (STATIC / "palette.js").read_bytes()
    assert hs["content-type"] == "text/javascript; charset=utf-8"
    assert hs["content-security-policy"] == server.CSP
    assert hs["x-content-type-options"] == "nosniff"


def test_palette_js_builds_with_el_only_and_reads_nothing_new():
    js = (STATIC / "palette.js").read_text()
    for word in ("createElement", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "fetch(",
                 "M.api(", "api(", "XMLHttpRequest", "sessionStorage", "cookie"):
        assert word not in js, word
    assert 'typeof module !== "undefined"' in js
    assert "mll-gui.panes.closed" in js


# ---------------------------------------------------------------------------------------------- AT4 panes (static)
def test_catalogue_collapse_button_and_body():
    html = index()
    aside = re.search(r'<aside id="catalogue"[^>]*>(.*?)</aside>', html, re.S).group(1)
    btn = re.search(r'<button\b[^>]*id="cat-collapse"[^>]*>', aside)
    assert btn and 'aria-expanded="true"' in btn.group(0) and 'aria-controls="cat-body"' in btn.group(0)
    assert aside.index('id="cat-collapse"') < aside.index('id="cat-body"')
    body = aside[aside.index('id="cat-body"'):]
    for node in ('id="search"', 'id="cat-list"', 'id="cat-all"'):
        assert node in body, node


def test_collapsed_panes_hide_without_removing():
    text = css()
    assert re.search(r"#catalogue\.collapsed\s+#cat-body\s*\{[^}]*display\s*:\s*none", text)
    assert re.search(r"\.adv\.nav-closed\s+#nav-tree\s*\{[^}]*display\s*:\s*none", text)
    assert re.search(r"#catalogue\.collapsed\s*\{[^}]*width\s*:", text)


def test_shortcuts_line_names_the_palette_and_the_pane_key():
    line = re.search(r'<p class="muted small">Click selects[^<]*</p>', index()).group(0)
    assert "t theme" in line and "p palette" in line and "[ pane" in line


# ---------------------------------------------------------------------------------------------- AT7 F1
def test_f1_free_update_joins_the_free_lists():
    assert ("free", "update") in introspect.FREE_LISTS
    cmd = {"path": ["free", "update"]}
    assert introspect.list_source(cmd, {"name": "source", "opts": ["--source"]}) == ("free_sources", True)
