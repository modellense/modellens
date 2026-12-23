# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.2.3: the Auto / Light / Dark theme switch.

T1 palette identity with 0.2.2 (one `light-dark` per variable), T2 `/theme.js` served from the allow-list, T3 the
index (blocking head script before the stylesheet, the radio group), T6 WCAG contrast of the pairs the page uses, T7
the static guards. T4/T5 are node tests (tests/js/theme.test.js, keys.test.js)."""
import re
from pathlib import Path

import pytest

from mll_gui import server

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"
CSP_022 = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

# Copied from `git show mll-gui-v0.2.2:plugins/mll-gui/mll_gui/static/app.css` (the light `:root` and the
# `@media (prefers-color-scheme: dark)` block), byte for byte.
LIGHT_022 = {"bg": "#ffffff", "fg": "#1d1f23", "muted": "#626873", "line": "#d9dce1", "panel": "#f5f6f8",
             "accent": "#2457c5", "ok": "#1a7f37", "bad": "#b42318", "warn": "#9a6700", "warnbg": "#fff4e5",
             "sel": "#e6eefc", "bar": "#2457c5", "brand-ink": "#0F1720", "brand-accent": "#B4690E"}
DARK_022 = {"bg": "#16181c", "fg": "#e6e8eb", "muted": "#9aa1ab", "line": "#30343b", "panel": "#1f2227",
            "accent": "#7aa2ff", "ok": "#4ac26b", "bad": "#ff7b72", "warn": "#d29922", "warnbg": "#2b2416",
            "sel": "#22304d", "bar": "#7aa2ff", "brand-ink": "#C9CFD8", "brand-accent": "#F2A541"}

# 0.5.0 (review M3; AT0: additions only): the visual refresh's tokens, pinned by name. Colour tokens are
# light-dark() pairs (contrast rows below); the scales are plain values.
NEW_PAIRS_050 = {"hover": ("#eef1f5", "#262a31"), "shadow": ("#0f17201a", "#00000066"),
                 "btn-bg": ("#ffffff", "#23272d"), "btn-line": ("#b9bec6", "#454b54")}
# 0.6.0 (additions only): the console badges' own text colours, pinned by name
NEW_PAIRS_060 = {"badge-ok": ("#17702f", "#4ac26b"), "badge-warn": ("#875a00", "#d29922")}
# 0.7.0 (additions only): the monogram badges' eight backgrounds, pinned by name (text: var(--bg))
NEW_PAIRS_070 = {"mono-0": ("#2457c5", "#7aa2ff"), "mono-1": ("#1a7f37", "#4ac26b"), "mono-2": ("#b42318", "#ff7b72"),
                 "mono-3": ("#7c4dcc", "#c29bff"), "mono-4": ("#8a5a00", "#d29922"), "mono-5": ("#0e6f86", "#39c5cf"),
                 "mono-6": ("#b0306f", "#f778ba"), "mono-7": ("#57606a", "#9aa1ab")}
# 0.30.0 (additions only): the world map's sequential amber ramp (--map-1..5,
# one hue: light→dark in the light theme, separately chosen steps rising in contrast on the dark ground), --map-0 (no
# endpoints) and --map-edge (the 0.5 px borders, surface-coloured), pinned by name
MAP_TOKENS = {"map-0": ("#e3e5e9", "#2e3239"), "map-1": ("#e99d34", "#7a4c12"), "map-2": ("#cd8222", "#a0661a"),
              "map-3": ("#b4690e", "#c98424"), "map-4": ("#8c4f08", "#f2a541"), "map-5": ("#633604", "#fbd08a"),
              "map-edge": ("#ffffff", "#16181c")}
PLAIN_050 = {"s1": "4px", "s2": "8px", "s3": "12px", "s4": "16px", "s5": "24px", "radius": "6px", "radius-lg": "8px",
             "fs-sm": "12px", "fs": "14px", "fs-lg": "16px", "fs-xl": "20px",
             # 0.9.0: the embedded families lead both stacks; --font-mono is new (test_v090 pins the faces)
             "font": "'Space Grotesk', Inter, 'Helvetica Neue', Arial, system-ui, sans-serif",
             "font-mono": "'JetBrains Mono', ui-monospace, Menlo, monospace"}

PAIR = re.compile(r"--([a-z][a-z0-9-]*)\s*:\s*light-dark\(\s*([^,()]+?)\s*,\s*([^,()]+?)\s*\)\s*;")


def css():
    """app.css without its comments."""
    return re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(), flags=re.S)


def root_block():
    """The `:root { … }` rule: the one place the palette is written (0.12.0: element-scoped tokens elsewhere)."""
    return re.search(r"(?:^|\})\s*:root\s*\{([^}]*)\}", css(), re.M).group(1)


# 0.12.0 (A1 Map view, A3 special chips): the only custom properties declared outside :root, each scoped to an element
# (`--c` a cluster's colour = a monogram value, `--b` a badge's colour); they never redefine a palette name
LOCAL_TOKENS = {"c", "b"}


def palette():
    pairs = PAIR.findall(root_block())
    light = {n: a for n, a, _ in pairs}
    dark = {n: b for n, _, b in pairs}
    return light, dark


# ---------------------------------------------------------------------------------------------- T1 palette identity
def test_palette_is_0_2_2_light_and_dark_byte_for_byte():
    pairs = PAIR.findall(root_block())
    names = [n for n, _, _ in pairs]
    assert len(names) == len(set(names)), "a palette variable is written twice"
    light, dark = palette()
    assert {k: v for k, v in light.items() if k in LIGHT_022} == LIGHT_022
    assert {k: v for k, v in dark.items() if k in DARK_022} == DARK_022
    assert {k: (light[k], dark[k]) for k in light if k not in LIGHT_022} == \
        {**NEW_PAIRS_050, **NEW_PAIRS_060, **NEW_PAIRS_070, **MAP_TOKENS}    # 0.5.0: additions only (0.7.0: the monograms; 0.30.0: the map)


def test_plain_tokens_050_pinned_by_name():
    root = re.search(r"(?:^|\})\s*:root\s*\{([^}]*)\}", css(), re.M).group(1)
    plain = {n: v.strip() for n, v in re.findall(r"--([a-z][a-z0-9-]*)\s*:\s*([^;]+);", root) if "light-dark(" not in v}
    assert plain == PLAIN_050


def test_no_other_declaration_of_a_palette_variable():
    text = css()
    declared = re.findall(r"--([a-z][a-z0-9-]*)\s*:", root_block())
    outside = set(re.findall(r"--([a-z][a-z0-9-]*)\s*:", text.replace(root_block(), "", 1)))
    assert outside <= LOCAL_TOKENS, outside                 # 0.12.0: element-scoped tokens only, never a palette name
    # each once, colours only in their light-dark() form (0.5.0: plus the pinned additions)
    assert sorted(declared) == sorted([*LIGHT_022, *NEW_PAIRS_050, *NEW_PAIRS_060, *NEW_PAIRS_070, *MAP_TOKENS, *PLAIN_050])
    for name in LIGHT_022:
        assert len(re.findall(r"--" + re.escape(name) + r"\s*:", text)) == 1, name


def test_no_prefers_color_scheme_block_and_color_scheme_rules():
    text = css()
    assert "prefers-color-scheme" not in text
    root = re.search(r"(?:^|\})\s*:root\s*\{([^}]*)\}", text, re.M)
    assert root and re.search(r"(?:^|[;{\s])color-scheme\s*:\s*light dark\s*;", root.group(1))
    for mode in ("light", "dark"):
        rule = re.search(r':root\[data-theme="' + mode + r'"\]\s*\{([^}]*)\}', text)
        assert rule, mode
        assert re.fullmatch(r"\s*color-scheme\s*:\s*" + mode + r"\s*;?\s*", rule.group(1)), rule.group(1)
    assert len(re.findall(r"data-theme", text)) == 2


# ---------------------------------------------------------------------------------------------- T2 /theme.js
def test_theme_js_route_and_headers(gui):
    st, hs, body = gui.get("/theme.js")
    assert st == 200 and body == (STATIC / "theme.js").read_bytes()
    assert hs["content-type"] == "text/javascript; charset=utf-8"
    assert hs["x-content-type-options"] == "nosniff"
    assert hs["content-security-policy"] == server.CSP == CSP_022
    for k, v in server.HEADERS.items():
        assert hs[k.lower()] == v


@pytest.mark.parametrize("path", ["/../theme.js", "/%2e%2e/theme.js", "/static/theme.js", "/theme.js/", "/THEME.JS",
                                  "/Theme.js", "/theme.js%00", "/..%2ftheme.js", "/x/../theme.js", "/theme.mjs",
                                  "/theme.js%2f"])
def test_theme_js_traversal_and_case_variants_404(gui, path):
    st, hs, body = gui.get(path)
    assert st == 404, path
    assert hs["content-security-policy"] == server.CSP


# ---------------------------------------------------------------------------------------------- T3 index.html
def index():
    return (STATIC / "index.html").read_text()


def test_theme_script_blocks_in_head_before_the_stylesheet():
    html = index()
    head = re.search(r"<head>(.*?)</head>", html, re.S).group(1)
    tag = '<script src="/theme.js"></script>'
    assert head.count(tag) == 1 and html.count("/theme.js") == 1
    assert head.index(tag) < head.index('<link rel="stylesheet" href="/app.css">')
    first = re.search(r"<script\b[^>]*>", head).group(0)
    assert first == '<script src="/theme.js">'                       # first script; no defer, no async
    assert "defer" not in first and "async" not in first


def test_index_no_inline_script_or_style():
    html = index()
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I):
        assert 'src="/' in m.group(1) and m.group(2) == "", m.group(0)
    assert "<style" not in html.lower()
    assert re.search(r"\sstyle\s*=", html, re.I) is None
    assert re.search(r"\son[a-z]+\s*=", html, re.I) is None


def test_theme_switch_in_the_settings_panel():
    """0.2.4: the three radios became one switch (test_v024 checks its attributes). 0.53.0: in Settings → Look, no longer in the header."""
    html = index()
    header = re.search(r'<header id="top">(.*?)</header>', html, re.S).group(1)
    look = re.search(r'<div id="set-look"(.*?)<div id="set-running"', html, re.S).group(1)
    assert 'id="theme-switch"' in look and 'role="switch"' not in header
    assert "<fieldset" not in header and 'name="theme"' not in header


def test_theme_status_live_region_in_the_header():
    """Fix round R2: a visually hidden polite live region announces a user's change (theme.js fills it)."""
    header = re.search(r'<header id="top">(.*?)</header>', index(), re.S).group(1)
    m = re.search(r'<span id="theme-status"([^>]*)></span>', header)
    assert m and 'class="sr"' in m.group(1) and 'aria-live="polite"' in m.group(1)


def test_shortcuts_line_names_t():
    assert "t theme" in index()


# ---------------------------------------------------------------------------------------------- T6 contrast
def lum(hexv):
    h = hexv.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def ratio(a, b):
    la, lb = sorted((lum(a), lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def rule_decl(selector, prop):
    """The value of `prop` in the rule whose selector is exactly `selector` (one rule, one declaration)."""
    found = [m.group(1) for m in re.finditer(r"(?:^|\})\s*" + re.escape(selector) + r"\s*\{([^}]*)\}", css(), re.M)]
    vals = [v.strip() for body in found for p, v in re.findall(r"([a-z-]+)\s*:\s*([^;]+)", body) if p == prop]
    assert len(vals) == 1, (selector, prop, vals)
    return vals[0]


def resolve(value, theme):
    light, dark = palette()
    pal = light if theme == "light" else dark
    m = re.fullmatch(r"var\(--([a-z0-9-]+)\)", value.strip())
    if m:
        return pal[m.group(1)]
    assert re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", value.strip()), value
    return value.strip()


# body and status text on the grounds it actually appears on (list where each one is used)
TEXT_PAIRS = [(f, g) for f in ("fg", "muted", "accent", "ok", "bad", "warn") for g in ("bg", "panel")] + \
             [("fg", "sel"), ("muted", "sel"), ("fg", "warnbg")] + \
             [("fg", "hover"), ("muted", "hover"), ("accent", "hover"), ("fg", "btn-bg"), ("bad", "btn-bg")]   # 0.5.0
# rules that set their own text colour on a coloured ground: (selector, ground property)
RULE_PAIRS = [("button.primary", "background"), (".verdict.pass", "background"), (".verdict.fail", "background"),
              (".verdict.inc", "background"), ("tr.differs td.diff-mark", None),
              (".panel.warn", "background"),     # fix round R1: the warning panels' text (was --warn on --warnbg)
              ("button.danger", "background")]   # 0.5.0 (A7): text on the danger button


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("fg,bg", TEXT_PAIRS)
def test_text_contrast_aa(theme, fg, bg):
    r = ratio(resolve(f"var(--{fg})", theme), resolve(f"var(--{bg})", theme))
    assert r >= 4.5, (theme, fg, bg, round(r, 2))


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("selector,ground", RULE_PAIRS)
def test_rule_contrast_aa(theme, selector, ground):
    color = resolve(rule_decl(selector, "color"), theme)
    back = resolve(rule_decl(selector, ground), theme) if ground else resolve("var(--warnbg)", theme)
    r = ratio(color, back)
    assert r >= 4.5, (theme, selector, round(r, 2))


# 0.6.0: each console badge's text on the grounds it appears on: its own background, the console's, and the
# shown and hovered entry rows
BADGE_RULES = [".badge.plan", ".badge.running, .badge.stopped", ".badge.ok", ".badge.failed, .badge.refused"]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("ground", ["bg", "panel", "sel", "hover"])
@pytest.mark.parametrize("selector", BADGE_RULES)
def test_badge_contrast_aa(theme, ground, selector):
    r = ratio(resolve(rule_decl(selector, "color"), theme), resolve(f"var(--{ground})", theme))
    assert r >= 4.5, (theme, selector, ground, round(r, 2))


def test_fixed_rules_use_the_page_background_as_text():
    """Plan scope 6: the fix is in the rules (`color: var(--bg)`), never in the palette."""
    for sel in ("button.primary", "button.danger", ".verdict.pass", ".verdict.fail", ".verdict.inc"):
        assert rule_decl(sel, "color") == "var(--bg)", sel
    assert "#fff;" not in css().replace(" ", "") and "#000;" not in css().replace(" ", "")


# ---------------------------------------------------------------------------------------------- T7 static guards
def test_theme_js_is_allow_listed_and_nothing_else_new():
    assert server.HEAD_SCRIPTS == ("theme.js", "splash.js")          # 0.9.0 (AT0): splash.js, the second head script
    assert server.FILES["/theme.js"] == ("theme.js", "text/javascript; charset=utf-8")
    expected = {"/", "/index.html", "/app.css", "/mll-favicon.svg", "/theme.js", *[f"/{n}" for n in server.SCRIPTS],
                "/splash.js", "/splash.css", "/probe3d.css", "/skinhost.css", *[f"/{n}" for n in server.FONTS]}     # 0.9.0: the splash files and the fonts; 0.52.0: the 3D skin's styles; 0.55.0: the app skins' frame
    assert set(server.FILES) == expected
    assert "theme.js" not in server.SCRIPTS and "splash.js" not in server.SCRIPTS
    assert server.SCRIPTS == ("core.js", "serverwatch.js", "sorttable.js", "router.js", "keys.js", "header.js", "runbutton.js", "catalogue.js", "drawer.js", "widgets.js", "intensity.js", "dupes.js", "tab_overview.js",
                              "tab_evidence.js", "tab_history.js", "tab_weights.js", "tab_evals.js", "tab_modify.js",
                              "tab_chat.js", "compare.js", "advanced.js", "stepbutton.js", "free.js", "discover.js", "specialcat.js", "hostgroups.js",
                              "watchlist.js", "opaque.js", "monogram.js", "history.js", "shell.js", "skins.js", "probe3d.js", "newanalysis.js", "settings.js", "wizard.js", "prompts.js", "proxy.js",
                              "monitor.js", "palette.js", "contextmenu.js", "map.js", "world.js", "endpoints.js", "skinhost.js", "workspace.js")
    # 0.4.0; 0.6.0: palette.js; 0.7.0: monogram/history/shell/newanalysis; 0.8.0: tab_chat.js; 0.10.0: special.js,
    # watchlist.js; 0.12.0: specialcat.js (A3), contextmenu.js (A2), map.js (A1); tab_actions.js gone (A5); 0.15.0: endpoints.js; 0.20.0: proxy.js
    # 0.17.0: widgets.js (switches, sliders, folder browser) and dupes.js (catalogue duplicates); 0.19.0: wizard.js, prompts.js
    # 0.23.0: header.js (the Options menu, the local-only badge); 0.24.0: discover.js (was special.js); 0.26.0: runbutton.js; 0.29.0: monitor.js
    # 0.26.1: stepbutton.js (the one button in the pages; after advanced.js, whose helpers it uses)
    # 0.30.0: world.js (the generated Natural Earth outlines; before endpoints.js, which draws them)
    # 0.53.0: settings.js (the Settings panel; header.js keeps the badge)
    # 0.34.0: serverwatch.js (the "GUI stopped" screen; right after core.js, whose api() calls it)


def test_theme_js_is_guarded_for_node_and_dom_free_at_top_level():
    js = (STATIC / "theme.js").read_text()
    assert 'typeof module !== "undefined"' in js
    assert 'typeof document !== "undefined"' in js and 'typeof window !== "undefined"' in js
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "cookie", "fetch(",
                 "XMLHttpRequest", "sessionStorage", "indexedDB"):
        assert word not in js, word
    assert js.count("localStorage") >= 1 and "mll-gui.theme" in js


def test_confirm_points_are_marked():
    """every plan → confirm button carries data-confirm (list them)."""
    adv = (STATIC / "advanced.js").read_text()
    mod = (STATIC / "tab_modify.js").read_text()
    # 0.26.0 (review m5): the one button per form (id confirm); runbutton.js sets data-confirm only in the Run,
    # Run now and Remove states
    assert len(re.findall(r'id: "confirm"', adv)) == 2 and "M.runButton.paint(c," in adv
    rb = (STATIC / "runbutton.js").read_text()
    assert 'if (st.confirm) btn.setAttribute("data-confirm", "1"); else btn.removeAttribute("data-confirm");' in rb
    # 0.26.1: Modify, edit search and directions are stepbutton.js's two-step button; its Apply carries
    # data-confirm through runbutton.js's paint (the only writer)
    for text in ('run: "Apply"', 'run: "Apply chosen edit"', 'run: "Write directions"'):
        assert text in mod, text
    assert len(re.findall(r'M\.stepButton\.local\(', mod)) == 3 and '"data-confirm"' not in mod


# 0.7.0: each monogram badge's text (the page background) on its own background, both themes
MONO_RULES = [f".mono.m{i}" for i in range(8)]


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("selector", MONO_RULES)
def test_mono_badge_contrast_aa(theme, selector):
    assert rule_decl(selector, "color") == "var(--bg)"
    assert rule_decl(selector, "background") == f"var(--mono-{selector[-1]})"
    r = ratio(resolve(rule_decl(selector, "color"), theme), resolve(rule_decl(selector, "background"), theme))
    assert r >= 4.5, (theme, selector, round(r, 2))


# 0.30.0: the map ramp. OKLCH L strictly falls 1→5 on the light ground and the
# contrast against the dark ground strictly rises 1→5; --map-5 ≥ 3:1 against --bg and --panel in both themes; --map-0
# visible against --bg (≥ 1.2:1); the map's rules read the tokens
def oklch_l(hexv):
    h = hexv.lstrip("#")
    lin = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        lin.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    r, g, b = lin
    lm = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    mm = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    sm = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    return 0.2104542553 * lm ** (1 / 3) + 0.7936177850 * mm ** (1 / 3) - 0.0040720468 * sm ** (1 / 3)


def test_map_ramp_monotone_and_contrast():
    light, dark = palette()
    steps = [f"map-{i}" for i in range(1, 6)]
    ls = [oklch_l(light[n]) for n in steps]
    assert all(a > b for a, b in zip(ls, ls[1:])), ls                       # light theme: light → dark
    cs = [ratio(dark[n], dark["bg"]) for n in steps]
    assert all(a < b for a, b in zip(cs, cs[1:])), cs                       # dark theme: rising contrast on the ground
    dls = [oklch_l(dark[n]) for n in steps]
    assert all(a < b for a, b in zip(dls, dls[1:])), dls
    for pal in (light, dark):
        for ground in ("bg", "panel"):
            assert ratio(pal["map-5"], pal[ground]) >= 3.0, (ground, pal["map-5"])
        assert ratio(pal["map-0"], pal["bg"]) >= 1.2
        assert ratio(pal["map-0"], pal["map-1"]) >= 1.2                     # no data never reads as one endpoint
    assert light["map-edge"] == light["bg"] and dark["map-edge"] == dark["bg"]


def test_map_rules_read_the_tokens():
    assert rule_decl(".ep-country", "fill") == "var(--map-0)"
    assert rule_decl(".ep-country", "stroke") == "var(--map-edge)"
    assert rule_decl(".ep-country", "stroke-width") == "0.5px"
    for i in range(6):
        assert rule_decl(f".ep-country.q{i}, .ep-swatch.q{i}", "fill") == f"var(--map-{i})"
        assert rule_decl(f".ep-country.q{i}, .ep-swatch.q{i}", "background") == f"var(--map-{i})"
