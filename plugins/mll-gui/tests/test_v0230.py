# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.23.0 (plan): the header markup (nav, the Dark
switch as before, + New analysis, the local-only badge, the Options menu holding Commands and Status), header.js served and listed, the Status page
sharing the one /api/start reply, and the visible words (Commands, never Advanced)."""
import re
from pathlib import Path

from mll_gui import server

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"


def header():
    html = (STATIC / "index.html").read_text()
    return re.search(r'<header id="top">(.*?)</header>', html, re.S).group(1)


def test_at5_nav_has_the_views_only():
    nav = re.search(r'<nav aria-label="views" class="views">(.*?)</nav>', header(), re.S).group(1)
    assert re.findall(r'\bid="(nav-[a-z]+)"', nav) == ["nav-models", "nav-discover",
                                                       "nav-monitor"]   # 0.29.0: Monitor (was Proxy); 0.24.0: Discover; Prompts moved to Options (owner); 0.25.0: Models
    assert "Advanced" not in nav and "#/new" not in nav and "#/advanced" not in nav


def test_at5_right_group_order_and_badge():
    h = header()
    right = re.search(r'<div class="hright">(.*)</div>\s*<span id="theme-status"', h, re.S).group(1)
    ids = [i for i in re.findall(r'\bid="([a-z-]+)"', right) if i in ("nav-new", "key-set", "umenu-btn")]
    assert ids == ["nav-new", "key-set", "umenu-btn"]
    assert re.search(r'<a href="#/new" id="nav-new" class="btn-primary"[^>]*>\+ New analysis</a>', right)
    badge = re.search(r'<a href="#/status" id="key-set"[^>]*>(.*?)</a>', right, re.S).group(1)
    assert 'id="key-dot"' in badge and 'aria-hidden="true"' in badge and "local only" in badge
    assert re.search(r'<span id="key-sr" class="sr">[^<]+</span>', badge)
    assert "single-user machine only (O3): see the Advanced start page" not in h


def test_at5_menu_markup():
    h = header()
    btn = re.search(r'<button[^>]*id="umenu-btn"[^>]*>', h).group(0)
    for attr in ('aria-haspopup="menu"', 'aria-expanded="false"', 'aria-controls="umenu"'):
        assert attr in btn, attr
    assert re.search(r'<button[^>]*id="umenu-btn"[^>]*>Options</button>', h)          # a text button
    menu = re.search(r'<div id="umenu"[^>]*>(.*?)</div>', h, re.S)
    assert 'role="menu"' in menu.group(0) and " hidden>" in menu.group(0)
    body = menu.group(1)
    items = re.findall(r'<(a|button)\b[^>]*role="(menuitem(?:checkbox)?)"[^>]*\bid="([a-z-]+)"|<(a|button)\b[^>]*\bid="([a-z-]+)"[^>]*role="(menuitem(?:checkbox)?)"', body)
    ids = [x[2] or x[4] for x in items]
    assert ids == ["umenu-commands", "umenu-prompts", "umenu-status", "umenu-intensity"]   # 0.24.0 (owner): Prompt sets; 0.39.0: the default probe intensity
    assert "Replay" not in body and 'id="theme-switch"' not in body
    # the Dark switch is back in the header, right after the nav, as in 0.22.0
    sw = re.search(r'<button[^>]*id="theme-switch"[^>]*>', h)
    assert sw and sw.start() > h.index("</nav>") and sw.start() < h.index('<div class="hright">')
    assert 'role="switch"' in sw.group(0) and 'aria-checked="false"' in sw.group(0) and 'aria-label="Dark theme"' in sw.group(0)
    # the live region that announces a theme change stays outside the hidden menu (review M3)
    assert 'id="theme-status"' not in body and 'id="theme-status"' in h


def test_at5_header_js_is_served_and_listed():
    assert "header.js" in server.SCRIPTS
    assert server.SCRIPTS.index("header.js") < server.SCRIPTS.index("workspace.js")
    html = (STATIC / "index.html").read_text()
    assert '<script src="/header.js" defer></script>' in html
    js = (STATIC / "header.js").read_text()
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "setTimeout", "setInterval",
                 "requestAnimationFrame", "localStorage", "sessionStorage", "http://", "https://"):
        assert word not in js, word


def test_at7_status_and_keyset_share_the_one_start_reply():
    adv = (STATIC / "advanced.js").read_text()
    assert "showStart" not in adv and "M.startPending" not in adv
    body = re.search(r"async function showStatus\(container\)\s*\{(.*?)\n\}", adv, re.S).group(1)
    assert "startReply()" in body and '$("key-set")' not in body and "key-set" not in body
    assert re.search(r"function startReply\(\)\s*\{\s*return M\.header && M\.header\.startShared \? M\.header\.startShared\(M\)", adv)
    ks = re.search(r"async function keySet\(\)\s*\{(.*?)\n\}", adv, re.S).group(1)
    assert "startReply()" in ks and "/api/start" not in ks
    hdr = (STATIC / "header.js").read_text()
    assert 'typeof e.startInflight === "function"' in hdr


def test_keys_help_names_n():
    html = (STATIC / "index.html").read_text()
    assert "n new analysis" in html


def test_shellparse_says_commands():
    src = (Path(server.__file__).parent / "shellparse.py").read_text()
    assert "the Commands form shows each command's help" in src and "Advanced form shows" not in src
