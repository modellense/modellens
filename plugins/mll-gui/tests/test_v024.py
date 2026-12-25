# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.2.4 (2, 5, 6): field labels on the real forms (node), the one
theme switch (markup and CSS), pick-list sources per field and `/api/reads/lists` (no secret in any list), long cells."""
import json
import re
import subprocess
from pathlib import Path

import pytest

import gfix
from test_js import JS, node_or_skip

STATIC = Path(__file__).resolve().parents[1] / "mll_gui" / "static"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def forms():
    from mll_gui import introspect
    return introspect.forms(gfix.real_tree())


def fld(forms, path, name):
    for g in forms:
        for c in g["commands"]:
            if c["path"] == list(path):
                for f in c["fields"]:
                    if f["name"] == name:
                        return f
                raise KeyError(name)
    pytest.skip(f"{' '.join(path)} is not loaded here")


# ---------------------------------------------------------------- A1 labels (node, on the real forms)
def test_a1_labels_on_the_real_forms(forms, tmp_path):
    node = node_or_skip()
    f = tmp_path / "forms.json"
    f.write_text(json.dumps(forms))
    r = subprocess.run([node, "--test", str(JS / "v024.test.js")], capture_output=True, text=True, timeout=120,
                       cwd=str(JS), env={"MLL_GUI_FORMS": str(f), "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"})
    assert r.returncode == 0, (r.stdout[-4000:], r.stderr[-2000:])
    assert "skipped 0" in r.stdout


# ---------------------------------------------------------------- A2 theme switch markup
def test_a2_one_theme_switch():
    html = (STATIC / "index.html").read_text()
    header = re.search(r'<header id="top">(.*?)</header>', html, re.S).group(1)
    assert "<fieldset" not in header and 'type="radio"' not in header
    # 0.13.0: the brand replay button is the header's other button; one switch only.
    # 0.23.0: the Options menu button joins; the switch stays in the header as before
    # 0.25.0: the Models view's Map | List radios (role="radio" buttons, not a theme switch) sit before it
    # 0.26.0: the Plan first switch right after it (same markup; not a theme control)
    assert re.findall(r'<button\b[^>]*\bid="([^"]+)"', header) == ["brand-replay", "ms-map", "ms-list", "top-theme", "top-planfirst", "settings-btn"]
    # 0.53.0: the switches are in the Settings panel: and in the header again, same markup
    panel = re.search(r'<section id="settings"(.*?)</section>', html, re.S).group(1)
    sw = re.findall(r'<button\b[^>]*role="switch"[^>]*>', panel)
    assert len(sw) == 2 and 'id="planfirst-switch"' in sw[1]
    b = sw[0]
    for attr in ('type="button"', 'role="switch"', 'id="theme-switch"', 'aria-checked="false"', 'aria-label="Dark theme"'):
        assert attr in b, attr
    assert 'id="theme-status"' in header and 'aria-live="polite"' in header
    css = (STATIC / "app.css").read_text()
    assert 'button.switch[aria-checked="true"]' in css
    assert ":focus-visible" in css
    assert "t theme" in html


def test_a7_no_source_where_values_are_unknown(forms):
    assert fld(forms, ("scan",), "path")["source"] is None
    assert fld(forms, ("show",), "pid")["source"] is None and fld(forms, ("show",), "pid")["widget"] == "model"


def test_a7_lists_route_is_same_site_only(gui):
    st, _, _ = gui.get("/api/reads/lists", {"Origin": "http://evil.example"})
    assert st == 403


def test_m3_version_floor():
    txt = (ROOT / "pyproject.toml").read_text()
    m = re.search(r'"modellens>=(\d+)\.(\d+)\.(\d+)"', txt)          # 0.4.0 raised it to 0.33.0 (test_v040)
    assert m and tuple(map(int, m.groups())) >= (0, 30, 1)


# ---------------------------------------------------------------- A8 long cells (CSS)
def test_a8_long_cell_css():
    css = (STATIC / "app.css").read_text()
    assert re.search(r"td\.long\s*\{[^}]*max-width:\s*36em", css)
    assert re.search(r"td\.long\s*>\s*\.cell\s*\{[^}]*max-height:\s*12em[^}]*overflow:\s*auto", css)
    assert re.search(r"table\.ev td:not\(\.long\)\s*\{[^}]*white-space:\s*nowrap", css)
    assert re.search(r"\.tscroll\s*\{[^}]*overflow-x:\s*auto", css)
