# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.5.0 (plan mll-gui v0.5.0): acceptance 2 (every command of the 0.4.2 nav reachable in the
folded tree, through node), 3 (`/api/tree` versions), and the static side of 4-8 (one catalogue button, Esc help text,
no plan box in the form, the console's elements). The node parts are in tests/js/v050.test.js."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import gfix
from test_js import node_or_skip

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"
JS = Path(__file__).resolve().parent / "js"


def _labels_042(forms):
    """What 0.4.2's renderNav listed: every command of every group, with its excluded mark."""
    return sorted((g["group"], c["label"], c.get("excluded") or "") for g in forms for c in g["commands"])


# ---------------------------------------------------------------- acceptance 2
def test_every_042_nav_command_is_reachable_in_the_folded_tree():
    from mll_gui import introspect
    node = node_or_skip()
    forms = introspect.forms(gfix.real_tree())
    script = ("const { M } = require('./load.js');"
              "const groups = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
              "const rows = M.advanced.navTree(groups, new Set(), null);"
              "const out = []; let sec = null;"
              "for (const r of rows) { if (r.type === 'section') sec = r.label;"
              " if (r.type === 'cmd') out.push([sec, r.cmd.label, r.excluded || '']); }"
              "process.stdout.write(JSON.stringify(out));")
    r = subprocess.run([node, "-e", script], input=json.dumps(forms), capture_output=True, text=True, timeout=60,
                       cwd=str(JS))
    assert r.returncode == 0, r.stderr[-3000:]
    got = sorted(tuple(x) for x in json.loads(r.stdout))
    assert got == _labels_042(forms)
    assert any(lbl == "free check" for _, lbl, _ in got) and any(ex for _, _, ex in got)


# ---------------------------------------------------------------- acceptance 3
def test_api_tree_carries_versions(gui):
    from modellens import plugin_api
    from mll_gui import __version__
    st, _, body = gui.get("/api/tree")
    assert st == 200
    doc = json.loads(body)
    v = doc["versions"]
    assert v["core"] == plugin_api.core_version()
    assert v["mll-gui"] == __version__
    assert isinstance(v["plugins"], dict) and "Core" not in v["plugins"]
    assert "groups" in doc


def test_versions_come_from_the_tree_headings_only():
    from mll_gui import server
    tree = [{"group": "Core", "commands": []}, {"group": "mll-cost 0.1.2", "commands": []},
            {"group": "odd", "commands": []}]
    v = server.versions(tree)
    assert v["plugins"] == {"mll-cost": "0.1.2"}


def test_versions_set_only_through_attributes_or_text():
    ws = (STATIC / "workspace.js").read_text()
    assert 'setAttribute("title", M.advanced.versionTitle(' in ws
    html = (STATIC / "index.html").read_text()
    assert re.search(r'<h1 class="brand" id="brand"', html)


# ---------------------------------------------------------------- acceptance 4-6: the static side
def test_one_catalogue_open_close_button():
    html = (STATIC / "index.html").read_text()
    assert 'id="cat-all"' in html
    assert "cat-open-all" not in html and "cat-close-all" not in html
    assert "aria-pressed" not in html


def test_help_texts_say_esc_console():
    html = (STATIC / "index.html").read_text()
    assert "Esc console" in html
    assert "Show / hide (Esc)" in html


def test_the_form_has_no_plan_box():
    adv = (STATIC / "advanced.js").read_text()
    assert "plan-out" not in adv and "keyless-out" not in adv
    assert 'querySelectorAll("#acks input.ack")' in adv          # review M2: the ticks are read from the form
    assert '$("typed-count")' in adv


def test_console_elements():
    html = (STATIC / "index.html").read_text()
    for i in ("console", "console-handle", "console-list", "console-out", "console-stop", "console-copy",
              "console-toggle", "console-cmd", "console-status", "console-title"):
        assert f'id="{i}"' in html, i
    assert 'role="separator"' in html
    assert 'id="drawer' not in html                     # the console replaced the drawer (drawer.js keeps its name)
