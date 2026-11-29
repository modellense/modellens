# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.13.0 (plan mll-gui v0.13.0, lite): the static side. AT1 the brand is a native button inside
the heading with the accessible name, wired to the replay by its click only; AT4 `--no-splash` serves the page with the
button and the splash files empty; S4 the lift layer's rules (no pointer, no transition, ≥ 4.5:1 in both themes); AT7
nothing new in the script allow-list, no timer or requestAnimationFrame in the changed scripts."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import gfix
from mll_gui import server
from test_theme import css, ratio, resolve, rule_decl

STATIC = Path(server.__file__).resolve().parent / "static"
LABEL = "Play the start-up animation"


def header():
    return re.search(r'<header id="top">(.*?)</header>', (STATIC / "index.html").read_text(), re.S).group(1)


def test_at1_brand_button_inside_the_heading():
    h = header()
    h1 = re.search(r'<h1 class="brand" id="brand"[^>]*>(.*?)</h1>', h, re.S).group(1)
    btn = re.fullmatch(r'<button\b([^>]*)>(.*)</button>', h1.strip(), re.S)
    assert btn, "the heading holds exactly the button"
    attrs = dict(re.findall(r'([a-z-]+)="([^"]*)"', btn.group(1)))
    assert attrs == {"type": "button", "id": "brand-replay", "class": "brand-replay", "aria-label": LABEL, "title": LABEL}
    inner = btn.group(2)
    assert inner.startswith('<img src="/mll-favicon.svg" alt="" width="32" height="32">')
    assert re.sub(r"<[^>]+>", "", inner) == "ModeLLens"
    assert "onclick" not in h and "<script" not in h


def test_at1_native_click_only_and_the_title():
    ws = (STATIC / "workspace.js").read_text()
    i = ws.index('$("brand-replay")'); block = ws[i:ws.index("\n    }\n", i)]
    assert 'addEventListener("click", () => { M.replaySplash(replayBtn, document, window); })' in block
    assert "keydown" not in block, "Enter/Space come through the native button's click (no double replay)"
    assert 'replayBtn.setAttribute("title", M.brandTitle(M.advanced.versionTitle(v)))' in ws
    assert 'setAttribute("title", M.advanced.versionTitle(' in ws          # 0.5.0's pin kept on the heading


def test_at1_button_reset_keeps_the_brand_look():
    rule = rule_decl("header h1.brand .brand-replay", "background")
    assert rule == "none"
    assert rule_decl("header h1.brand .brand-replay", "color") == "inherit"
    assert rule_decl("header h1.brand .brand-replay", "font") == "inherit"
    assert rule_decl("header h1.brand .brand-replay:focus-visible", "outline").startswith("2px solid")


def test_at4_no_splash_page_keeps_the_button_and_the_splash_files_are_empty(lens):
    app, srv, c = gfix.serve(lens, gfix.Recorder(), no_splash=True)
    try:
        st, hs, body = c.get("/")
        assert st == 200 and b'id="brand-replay"' in body and LABEL.encode() in body
        for path in server.SPLASH_FILES:
            st, hs, body = c.get(path)
            assert st == 200 and body == b""
        st, hs, body = c.get("/core.js")
        assert b"start-up animation off (--no-splash)" in body       # the title the button then carries
    finally:
        gfix.stop(srv)


def test_s4_lift_layer_rules():
    text = css()
    assert re.search(r"\.map-svg \.lift\s*\{\s*pointer-events:\s*none;\s*\}", text)
    lift_rules = re.findall(r"\.map-lift[^{]*\{([^}]*)\}", text)
    assert len(lift_rules) == 2 and not any("transition" in r or "animation" in r for r in lift_rules)
    assert rule_decl(".map-lift .lift-t", "font-size") == "14px"


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_s4_lift_contrast_aa(theme):
    fg = resolve(rule_decl(".map-lift .lift-t", "fill"), theme)
    bg = resolve(rule_decl(".map-lift .lift-plate", "fill"), theme)
    assert ratio(fg, bg) >= 4.5, (theme, round(ratio(fg, bg), 2))


def test_at7_no_new_script_and_no_clock_in_the_changed_scripts():
    assert "brand.js" not in server.SCRIPTS and all("/lift" not in p for p in server.FILES)
    for name in ("splash.js", "map.js", "core.js", "workspace.js"):
        js = (STATIC / name).read_text()
        assert "setTimeout" not in js and "setInterval" not in js and "requestAnimationFrame" not in js, name
        assert "innerHTML" not in js and "insertAdjacentHTML" not in js, name


def test_at7_replay_never_touches_session_storage():
    js = (STATIC / "splash.js").read_text()
    body = js[js.index("function replay("):js.index("function isPlaying(")]
    assert "sessionStorage" not in body and "decide(" not in body and "startInflight" not in body
