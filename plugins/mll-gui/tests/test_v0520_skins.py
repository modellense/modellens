# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.52.0 (plan): the skins of New analysis. Probe all
takes an optional `verbose` (the 3D skin follows the job's request lines); the frame loop is an exception for one script."""
import re

import pytest

from mll_gui import server
from test_v0370_probe_all import list_capture, list_doc, served, summary          # noqa: F401 (served is a fixture)

STATIC = server.STATIC


def test_probe_all_verbose_is_optional_and_a_bool(served):          # noqa: F811
    _, rec, c = served
    rec.on_plan(list_doc(2), when=list_capture)
    _, d = summary(c)
    body = {"keyed": False, "part": 1, "digest": d["digest"]}
    st, out = c.jpost("/api/probe-all/plan", {**body, "verbose": True})
    assert st == 200, out
    assert "--verbose" in rec.captures[-1] or "-v" in rec.captures[-1]
    st, out = c.jpost("/api/probe-all/plan", body)
    assert st == 200, out
    assert "--verbose" not in rec.captures[-1] and "-v" not in rec.captures[-1]
    n = len(rec.captures)
    for bad in ("yes", 1, None):
        st, out = c.jpost("/api/probe-all/plan", {**body, "verbose": bad})
        assert st == 400, (bad, out)
    assert len(rec.captures) == n


def test_the_frame_loop_is_one_script_and_stops_off_screen():
    """Recorded exception to the 0.9.0 rule (no timers, no requestAnimationFrame): probe3d.js alone, asked for in one place
    behind `live()` (on the page and visible), and never re-armed off screen or when nothing moves."""
    users = [p.name for p in STATIC.glob("*.js") if "requestAnimationFrame(" in p.read_text()]
    assert users == ["probe3d.js"]
    js = (STATIC / "probe3d.js").read_text()
    assert js.count("requestAnimationFrame(") == 1
    assert "function kick(){if(!raf&&live())raf=requestAnimationFrame(frame)}" in js
    assert "live=()=>scn.isConnected&&!document.hidden" in js
    assert "if(busy&&seen3)kick()" in js


@pytest.mark.parametrize("name", ["skins.js", "probe3d.js", "probe3d.css"])
def test_new_files_are_served_and_load_nothing(name):
    assert server.FILES["/" + name][0] == name
    src = (STATIC / name).read_text()
    assert "url(" not in src and "@import" not in src and "import(" not in src


def test_every_style_of_the_skin_is_its_own():
    css = re.sub(r"/\*.*?\*/", "", (STATIC / "probe3d.css").read_text(), flags=re.S)
    css = re.sub(r"@media[^{]*\{(.*)\}\s*$", r"\1", css, flags=re.S)
    for sel in re.findall(r"([^{}]+)\{", css):
        for one in sel.split(","):
            assert "p3" in one, one


def test_hover_never_paints_over_the_picture():
    """app.css's `button:not(…)…:hover` outranks class rules, so the see-through buttons turned into
    solid blocks under the pointer. The skin's hover rules go by id."""
    css = (STATIC / "probe3d.css").read_text()
    assert "#p3-deck button:hover, #p3-edit:hover { background: none; }" in css
    assert "#p3-sites button.p3-host:hover, #p3-sites button.p3-host:focus-visible { background: none;" in css
