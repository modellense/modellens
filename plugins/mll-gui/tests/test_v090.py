# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.9.0 (lite): the start-up splash and the embedded fonts, server and
static side: AT1 serving and `--no-splash`, AT2 the font files and their licences, AT3 the brand mark and the motion
statics, AT4's CSS half (hidden without `html.splash`), AT6's route contract, AT7 the new files' statics. The page's side
(AT4 show rule and keys, AT5 wiring, AT6 boot lines) is in tests/js/v090.test.js."""
from __future__ import annotations

import hashlib
import inspect
import os
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

import gfix
from mll_gui import server
from test_static import FORBIDDEN
from test_theme import ratio

PKG = Path(__file__).resolve().parent.parent / "mll_gui"
STATIC = PKG / "static"
LICENCES = PKG / "licences"
ROOT = Path(__file__).resolve().parents[3]
BRAND = ROOT / "assets" / "brand"
NOTICES = ROOT / "THIRD_PARTY_NOTICES"
CSP = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"

FONTS = ("SpaceGrotesk-Regular.woff2", "SpaceGrotesk-Bold.woff2", "JetBrainsMono-Regular.woff2", "JetBrainsMono-SemiBold.woff2")
# the mll-gui 0.9.0 font record: the upstream files unmodified; SHA-256 of the bytes as shipped and the blob id
# (`hash-object`, checked by the owner against the upstream trees)
SHA256 = {"SpaceGrotesk-Regular.woff2": "c6620e3d49a9f9dba3be3aa93c89d6d5a51096cb1c616d2691edb630551d5da5",
          "SpaceGrotesk-Bold.woff2": "06d705cebbab916f0c0fe82b6c6f4cae06aa07fd6f5ee078421206040326ef63",
          "JetBrainsMono-Regular.woff2": "a9cb1cd82332b23a47e3a1239d25d13c86d16c4220695e34b243effa999f45f2",
          "JetBrainsMono-SemiBold.woff2": "918edad542a1da608fd2ba8daebaff9ac802309103fe760eed465b8b4e47faf1"}
BLOB = {"SpaceGrotesk-Regular.woff2": "568d15a2e9dc9d77b93d85a5bc4d8cf9d0d071ef",
        "SpaceGrotesk-Bold.woff2": "6025ccfa08b3f8d8d9383a61fb3a3a07c628553c",
        "JetBrainsMono-Regular.woff2": "40da427651937ac3b65ea6842f9448a810f719c6",
        "JetBrainsMono-SemiBold.woff2": "5ead7b0d6fc3c2e270fddf05f27d02d72250c566"}
SIZES = {"SpaceGrotesk-Regular.woff2": 42708, "SpaceGrotesk-Bold.woff2": 41780,
         "JetBrainsMono-Regular.woff2": 92164, "JetBrainsMono-SemiBold.woff2": 94472}
OFL = {"OFL-SpaceGrotesk.txt": ("cb512b9af44ff61e75e1aad387b7424cdfab36a3",
                                "Copyright 2020 The Space Grotesk Project Authors (https://github.com/floriankarsten/space-grotesk)"),
       "OFL-JetBrainsMono.txt": ("8bee4148c1d54dbf5dae6d6c117fc80414266abb",
                                 "Copyright 2020 The JetBrains Mono Project Authors (https://github.com/JetBrains/JetBrainsMono)")}
FACES = {("'Space Grotesk'", "400", "SpaceGrotesk-Regular.woff2"), ("'Space Grotesk'", "700", "SpaceGrotesk-Bold.woff2"),
         ("'JetBrains Mono'", "400", "JetBrainsMono-Regular.woff2"), ("'JetBrains Mono'", "600", "JetBrainsMono-SemiBold.woff2")}
FONT = "'Space Grotesk', Inter, 'Helvetica Neue', Arial, system-ui, sans-serif"
FONT_MONO = "'JetBrains Mono', ui-monospace, Menlo, monospace"


def blob_id(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def index():
    return (STATIC / "index.html").read_text()


def app_css():
    return re.sub(r"/\*.*?\*/", "", (STATIC / "app.css").read_text(), flags=re.S)


def splash_css():
    return re.sub(r"/\*.*?\*/", "", (STATIC / "splash.css").read_text(), flags=re.S)


# ---------------------------------------------------------------------------------------------- CSS reading helpers
KEYFRAMES = re.compile(r"@keyframes\s+([A-Za-z_-][\w-]*)\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}")
TIME = re.compile(r"^(\d*\.?\d+)(ms|s)$")
KEYWORDS = {"linear", "ease", "ease-in", "ease-out", "ease-in-out", "infinite", "forwards", "backwards", "both", "none",
            "normal", "reverse", "alternate", "alternate-reverse", "running", "paused", "step-start", "step-end"}


def decls(body: str) -> dict:
    out = {}
    for part in body.split(";"):
        if ":" in part:
            p, v = part.split(":", 1)
            out[p.strip()] = v.strip()
    return out


def keyframes(text: str) -> dict:
    """name -> {frame selector: {prop: value}}."""
    out = {}
    for m in KEYFRAMES.finditer(text):
        out[m.group(1)] = {sel.strip(): decls(body) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", m.group(2))}
    return out


def rules(text: str) -> list:
    """[(selector, {prop: value})] outside @keyframes; splash.css has no other at-rule."""
    plain = KEYFRAMES.sub("", text)
    assert "@" not in plain, "splash.css: plain rules and @keyframes only"
    return [(sel.strip(), decls(body)) for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", plain)]


def split_top(value: str) -> list:
    """Comma-split outside parentheses."""
    parts, depth, cur = [], 0, ""
    for ch in value:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur.strip())
    return parts


def secs(tok: str) -> float:
    m = TIME.match(tok)
    assert m, tok
    return float(m[1]) / (1000 if m[2] == "ms" else 1)


def anim(item: str) -> dict:
    """One `animation` shorthand item: name, duration, delay (seconds), count, steps, fill."""
    toks = re.findall(r"[a-zA-Z-]+\([^)]*\)|\S+", item)
    times = [t for t in toks if TIME.match(t)]
    names = [t for t in toks if re.fullmatch(r"[A-Za-z_-][\w-]*", t) and t not in KEYWORDS]
    steps = [int(m[1]) for t in toks for m in [re.fullmatch(r"steps\((\d+)(?:\s*,\s*[\w-]+)?\)", t)] if m]
    count = "infinite" if "infinite" in toks else 1.0
    return {"name": names[0] if names else None, "duration": secs(times[0]) if times else 0.0,
            "delay": secs(times[1]) if len(times) > 1 else 0.0, "count": count, "steps": steps[0] if steps else None,
            "fill": next((t for t in toks if t in ("forwards", "backwards", "both")), None)}


def anims(selector_part: str, exact: bool = False) -> dict:
    """name -> anim for every rule whose selector contains (or equals) `selector_part`."""
    out = {}
    for sel, d in rules(splash_css()):
        if "animation" in d and (sel == selector_part if exact else selector_part in sel):
            for item in split_top(d["animation"]):
                a = anim(item)
                out[a["name"]] = a
    return out


# ---------------------------------------------------------------------------------------------- AT1 serving
@pytest.mark.parametrize("path", ["/", "/splash.js", "/splash.css", *[f"/{n}" for n in FONTS]])
def test_at1_served_byte_equal_with_the_headers(gui, path):
    st, hs, body = gui.get(path)
    name, ctype = server.FILES[path]
    assert st == 200 and body and body == (STATIC / name).read_bytes()
    assert hs["content-type"] == ctype
    assert server.CSP == CSP                 # 0.55.0: the page itself may also frame this server's /skin/ paths
    assert hs["content-security-policy"] == CSP + (f"; frame-src http://{gui.host}/skin/" if path == "/" else "")
    for k, v in server.HEADERS.items():
        assert hs[k.lower()] == v or k == "Content-Security-Policy"
    if path.endswith(".woff2"):
        assert ctype == "font/woff2" and body[:4] == b"wOF2" and len(body) == SIZES[path[1:]]
    if path.endswith(".css"):
        assert ctype == "text/css; charset=utf-8"
    if path.endswith(".js"):
        assert ctype == "text/javascript; charset=utf-8"


def test_at1_allow_list():
    assert server.HEAD_SCRIPTS == ("theme.js", "splash.js")
    assert server.FONTS == FONTS
    assert server.SPLASH_FILES == ("/splash.js", "/splash.css")
    assert server.FILES["/splash.css"] == ("splash.css", "text/css; charset=utf-8")
    assert server.FILES["/splash.js"] == ("splash.js", "text/javascript; charset=utf-8")
    for n in FONTS:
        assert server.FILES[f"/{n}"] == (n, "font/woff2")
    assert "splash.js" not in server.SCRIPTS
    assert server.CSP == CSP                                   # font-src falls under default-src 'self'


def test_at1_no_splash_serves_the_two_splash_files_empty(lens, gui):
    assert server.App(lens, runner=gfix.Recorder()).no_splash is False
    rec = gfix.Recorder()
    app, srv, c = gfix.serve(lens, rec, no_splash=True)
    try:
        assert app.no_splash is True
        for path in server.SPLASH_FILES:
            st, hs, body = c.get(path)
            assert st == 200 and body == b"" and hs["content-length"] == "0"
            assert hs["content-type"] == server.FILES[path][1]
            for k, v in server.HEADERS.items():
                assert hs[k.lower()] == v
        for path in ("/", "/index.html", "/app.css", "/theme.js", "/core.js", *[f"/{n}" for n in FONTS]):
            st, hs, body = c.get(path)
            st0, hs0, body0 = gui.get(path)
            assert (st, hs["content-type"], body) == (st0, hs0["content-type"], body0), path
            assert body == (STATIC / server.FILES[path][0]).read_bytes()
        st, d = c.jget("/api/start")                      # the route is unchanged by the flag
        assert st == 200 and set(d) == {"version", "doctor", "key_set", "warning", "plan_first"}
    finally:
        gfix.stop(srv)


@pytest.mark.parametrize("path", ["/SPLASH.JS", "/Splash.css", "/splash.css/", "/../splash.js", "/%2e%2e/splash.js",
                                  "/static/splash.css", "/splash.js%00", "/splash.mjs", "/splash.css%2f",
                                  "/spacegrotesk-regular.woff2", "/SpaceGrotesk-Regular.WOFF2", "/SpaceGrotesk-Regular.woff",
                                  "/fonts/SpaceGrotesk-Regular.woff2", "/..%2fJetBrainsMono-Regular.woff2",
                                  "/JetBrainsMono-Regular.woff2/", "/JetBrainsMono-Bold.woff2", "/licences/OFL-SpaceGrotesk.txt",
                                  "/OFL-SpaceGrotesk.txt", "/x/../splash.css"])
def test_at1_case_and_traversal_variants_404(gui, path):
    st, hs, body = gui.get(path)
    assert st == 404, path
    assert hs["content-security-policy"] == server.CSP and b"wOF2" not in body


def test_at1_gui_help_names_no_splash(tmp_path, monkeypatch):
    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "gui", "--help"])
    assert r.exit_code == 0 and "--no-splash" in r.output and "--port" in r.output and "--host" not in r.output
    assert inspect.signature(server.run).parameters["no_splash"].default is False
    seen = []

    def fake_run(lens, port, open_browser, **kw):
        seen.append(kw)
        return 130
    monkeypatch.setattr(server, "run", fake_run)
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "gui", "--no-splash"])
    assert r.exit_code == 130 and seen[-1]["no_splash"] is True
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "gui"])
    assert r.exit_code == 130 and seen[-1]["no_splash"] is False


# ---------------------------------------------------------------------------------------------- AT2 fonts
def test_at2_font_bytes_match_the_record_and_the_notices():
    notices = NOTICES.read_text()
    for name in FONTS:
        data = (STATIC / name).read_bytes()
        assert len(data) == SIZES[name], name
        assert hashlib.sha256(data).hexdigest() == SHA256[name], name
        assert blob_id(data) == BLOB[name], name
        assert f"plugins/mll-gui/mll_gui/static/{name}" in notices and SHA256[name] in notices, name
    assert "OFL-1.1" in notices
    assert "floriankarsten/space-grotesk@2.0.0" in notices and "JetBrains/JetBrainsMono@v2.304" in notices
    for _, first in OFL.values():
        assert first in notices
    preamble = notices.split("Format of an entry")[0]
    assert "Space Grotesk" in preamble and "JetBrains Mono" in preamble      # the "Vendored files:" preamble names them


def test_at2_ofl_texts_shipped_as_package_data():
    assert sorted(p.name for p in LICENCES.iterdir()) == sorted(OFL)
    notices = NOTICES.read_text()
    for name, (blob, first) in OFL.items():
        data = (LICENCES / name).read_bytes()
        assert blob_id(data) == blob, name
        text = data.decode("utf-8")
        assert text.splitlines()[0] == first, name                     # the upstream files keep their CRLF endings
        head = text.split("This Font Software is licensed under the SIL Open Font License, Version 1.1.")[0]
        assert "Reserved Font Name" not in head, name          # nothing follows the copyright statement
        assert "SIL OPEN FONT LICENSE Version 1.1" in text
        assert f"plugins/mll-gui/mll_gui/licences/{name}" in notices
    pyproject = (PKG.parent / "pyproject.toml").read_text()
    assert re.search(r'mll_gui\s*=\s*\[\s*"static/\*"\s*,\s*"licences/\*"\s*,\s*"skinsdk/\*"\s*,\s*"skins/\*/\*"\s*\]', pyproject)
    assert not any(p.suffix == ".txt" for p in STATIC.iterdir())          # licences are not served


def test_at2_four_font_faces_served_locally():
    css = app_css()
    faces = re.findall(r"@font-face\s*\{([^}]*)\}", css)
    assert len(faces) == 4
    seen = set()
    for body in faces:
        d = decls(body)
        m = re.fullmatch(r'url\("/([A-Za-z-]+\.woff2)"\)\s+format\("woff2"\)', d["src"])
        assert m and m[1] in FONTS and server.FILES[f"/{m[1]}"] == (m[1], "font/woff2"), d
        assert d["font-display"] == "swap" and d.get("font-style", "normal") == "normal"
        seen.add((d["font-family"], d["font-weight"], m[1]))
    assert seen == FACES
    for p in (STATIC / "app.css", STATIC / "splash.css", STATIC / "index.html"):
        text = p.read_text()
        for word in ("http", "data:", "@import", "//cdn", "fonts.googleapis"):
            assert word not in text, (p.name, word)
        assert "//" not in text.replace(" // ", ""), p.name            # a protocol-relative URL; the strip's text is prose
    allowed = re.compile(r'"/(?:%s)"' % "|".join(map(re.escape, FONTS)))
    for p in STATIC.iterdir():
        if p.suffix == ".woff2":
            continue
        for m in re.finditer(r"url\(([^)]*)\)", p.read_text()):
            # 0.12.0 (A1): map.js's two in-document <defs> fragments fetch nothing (test_static pins the same set)
            assert allowed.fullmatch(m[1]) or (p.name == "map.js" and m[1] in ("#map-grid", "#map-arrow")), (p.name, m[0])


def test_at2_font_tokens_and_no_other_monospace_stack():
    css = app_css()
    root = re.search(r"(?:^|\})\s*:root\s*\{([^}]*)\}", css, re.M).group(1)
    d = decls(root)
    assert d["--font"] == FONT and d["--font-mono"] == FONT_MONO
    assert re.search(r"(?:^|\})\s*body\s*\{[^}]*font-family:\s*var\(--font\)", css)
    assert re.search(r"\.wordmark\s*\{[^}]*font-family:\s*var\(--font\)", css)
    assert len(re.findall(r"var\(--font-mono\)", css)) >= 8                 # every monospace rule of 0.8.0
    rest = re.sub(r"@font-face\s*\{[^}]*\}", "", css).replace(FONT, "").replace(FONT_MONO, "")
    for word in ("Space Grotesk", "JetBrains Mono", "ui-monospace", "Menlo", "monospace", "Inter,"):
        assert word not in rest, word


# ---------------------------------------------------------------------------------------------- AT3 brand and motion
def attrs(s: str) -> dict:
    return dict(re.findall(r'([A-Za-z:-]+)="([^"]*)"', s))


def mark_elements(text: str) -> list:
    return [(t, attrs(a)) for t, a in re.findall(r"<(circle|line|path)\b([^>]*?)/?>", text)]


def test_at3_inline_mark_equals_the_brand_asset():
    html = index()
    svg = re.search(r'<svg\b([^>]*)>(.*?)</svg>', html, re.S)
    assert svg and html.count("<svg") == 2                         # 0.53.0: the other is the header's hex bolt
    root = attrs(svg.group(1))
    asset = (BRAND / "mll-mark-dark.svg").read_text()
    assert root["viewBox"] == attrs(re.match(r"<svg\b([^>]*)>", asset).group(1))["viewBox"] == "0 0 240 240"
    assert "xmlns" not in root and "style" not in root and "mark" in root.get("class", "").split()
    ours, theirs = mark_elements(svg.group(2)), mark_elements(asset)
    assert len(theirs) == 7 and [t for t, _ in ours] == [t for t, _ in theirs]
    drawn = 0
    for (tag, o), (_, a) in zip(ours, theirs):
        for k, v in a.items():                      # every asset attribute, same value: geometry, stroke, fill, dots
            assert o.get(k) == v, (tag, k, o.get(k), v)
        extra = set(o) - set(a)
        if "draw" in o.get("class", "").split():
            drawn += 1
            assert "stroke-dasharray" not in a, tag                     # only solid strokes are drawn
            assert extra == {"class", "pathLength", "stroke-dasharray", "stroke-dashoffset"}, (tag, extra)
            assert (o["pathLength"], o["stroke-dasharray"], o["stroke-dashoffset"]) == ("1", "1", "1")
        else:
            assert extra <= {"class"}, (tag, extra)
    assert drawn == 4
    assert len(ours) == 7


def test_at3_every_draw_is_followed_by_a_zero_second_undash():
    kf = keyframes(splash_css())
    assert kf["draw"] == {"to": {"stroke-dashoffset": "0"}}
    assert kf["undash"]["to"]["stroke-dasharray"] == "none"
    seen = 0
    for sel, d in rules(splash_css()):
        if "animation" not in d or "draw" not in d["animation"]:
            continue
        items = [anim(x) for x in split_top(d["animation"])]
        names = [a["name"] for a in items]
        assert names.count("draw") == 1 and names.count("undash") == 1, sel
        i, j = names.index("draw"), names.index("undash")
        assert j > i, sel
        assert items[i]["fill"] == "forwards" and items[j]["fill"] == "forwards", sel
        assert items[j]["duration"] == 0 and abs(items[j]["delay"] - (items[i]["delay"] + items[i]["duration"])) < 1e-9, sel
        seen += 1
    assert seen == 4


def reduced_rules() -> list:
    out = []
    for sel, d in rules(splash_css()):
        parts = [s.strip() for s in sel.split(",")]
        if any(p.startswith("html.splash-reduced") for p in parts):
            assert all(p.startswith("html.splash-reduced") for p in parts), sel
            out.append((sel, d))
    return out


# the decorative animations' end states (S4: the final frame at once)
FINAL = [(".draw", "stroke-dashoffset", "0"), (".draw", "stroke-dasharray", "none"),
         (".spin", "opacity", "1"), (".spin", "transform", "none"), (".pop", "opacity", "1"), (".pop", "transform", "none"),
         (".sweep", "opacity", "0"), (".ping", "opacity", "0"),
         (".strip", "opacity", "1"), (".rule", "opacity", "1"), (".word", "opacity", "1"),
         (".tagline", "opacity", "1"), (".tagline", "transform", "none"), (".progress", "opacity", "1"),
         (".dots span", "background", "#F2A541"), (".st1", "visibility", "hidden"), (".st2", "visibility", "hidden"),
         (".st3", "visibility", "visible"), (".open", "opacity", "1"), (".open", "transform", "none"),
         (".corner", "opacity", "1"), (".bl", "width", "auto"), (".prompt", "visibility", "visible"),
         (".g", "color", "#C9CFD8"), (".g.key", "color", "#F2A541"), (".g.key", "font-weight", "700")]


def test_at3_reduced_block_sets_final_values_and_leaves_the_timers_alone():
    rr = reduced_rules()
    assert len(rr) >= 10
    text = "\n".join(f"{s} {{ {d} }}" for s, d in rr)
    for word in ("#splash ", "#splash{", "#splash,", "splash-auto", "splash-deadline", "splash-exit", "animation-duration",
                 "animation-delay"):
        assert word not in text, word
    assert not any(p.strip() == "html.splash-reduced #splash" for s, _ in rr for p in s.split(","))
    for frag, prop, value in FINAL:
        hits = [d for s, d in rr if any(p.strip().endswith(frag) for p in s.split(",")) and prop in d]
        assert any(d[prop] == value for d in hits), (frag, prop, value, hits)
    # every reduced rule but the key letters' recolouring stops its animation outright (never zeroes a duration)
    for s, d in rr:
        if s.strip().endswith(".g.key"):
            continue
        assert d.get("animation") == "none", s


def test_at3_timers_on_the_overlay_keyed_to_html_splash():
    hits = [(s, d) for s, d in rules(splash_css()) if "splash-deadline" in d.get("animation", "")]
    assert len(hits) == 1
    sel, d = hits[0]
    assert sel.startswith("html.splash ") and sel.split()[-1] == "#splash" and "," not in sel
    assert d["display"] == "block" and d["color-scheme"] == "dark"
    items = {a["name"]: a for a in (anim(x) for x in split_top(d["animation"]))}
    assert set(items) == {"splash-auto", "splash-deadline"}
    assert (items["splash-auto"]["duration"], items["splash-auto"]["delay"], items["splash-auto"]["fill"]) == (3.6, 0.0, "forwards")
    assert (items["splash-deadline"]["duration"], items["splash-deadline"]["delay"], items["splash-deadline"]["fill"]) == (0.0, 8.0, "forwards")
    kf = keyframes(splash_css())
    assert kf["splash-deadline"] == {"to": {"visibility": "hidden", "pointer-events": "none"}}
    assert all(frame == {"opacity": "1"} for frame in kf["splash-auto"].values()) and len(kf["splash-auto"]) == 2
    # every rule whose subject is the overlay itself is keyed to html.splash (app.css hides it otherwise)
    for s, _ in rules(splash_css()):
        for p in s.split(","):
            if p.strip().split()[-1].split(":")[0] == "#splash":
                assert p.strip().startswith("html.splash"), s


def test_at3_infinite_animations_cycle_slowly():
    found = []
    for sel, d in rules(splash_css()):
        for item in split_top(d.get("animation", "")):
            a = anim(item)
            if a["count"] == "infinite":
                found.append(sel)
                assert a["duration"] >= 1.0, (sel, item)
                assert a["steps"] is None or a["steps"] <= 2, (sel, item)
    assert len(found) >= 4                      # scanline flicker, caret, the two hex columns


def test_at3_text_contrast_on_the_ink_grounds():
    checked = 0
    for sel, d in rules(splash_css()):
        if sel.startswith("html.splash-reduced") or "color" not in d:
            continue
        c = d["color"]
        assert re.fullmatch(r"#[0-9A-F]{6}", c), (sel, c)
        glyph = any(p.strip().endswith(".g") for p in sel.split(","))        # unresolved scramble glyphs (aria-hidden)
        floor = 3.0 if glyph else 4.5
        for ground in ("#16212D", "#0F1720"):                                # the centre of the vignette and its edge
            r = ratio(c, ground)
            assert r >= floor, (sel, c, ground, round(r, 2))
        checked += 1
    assert checked >= 8


def test_at3_constants_pinned_and_no_var():
    text = splash_css()
    assert "var(" not in text and "!important" not in text
    btn = anims(".open")
    assert btn["rise"]["delay"] == 3.15 and btn["rise"]["duration"] == 0.45 and btn["rise"]["fill"] == "both"
    ex = anims("html.splash .scene.exit", exact=True)["splash-exit"]
    assert ex["duration"] == 0.45 and ex["fill"] == "forwards" and ex["delay"] == 0
    kf = keyframes(text)
    assert kf["splash-exit"] == {"to": {"opacity": "0", "transform": "scale(1.04)", "filter": "blur(4px)"}}
    rs = dict(rules(text))
    for k in range(1, 25):
        d = rs[f"html.splash .scene .dots span:nth-child({k})"]
        assert abs(secs(d["animation-delay"]) - (2.0 + (k - 1) * 0.045)) < 1e-9, k
    assert anims(".dots span", exact=False)["dot"]["fill"] == "forwards"
    assert kf["dot"]["to"]["background"] == "#F2A541"
    # the reveal: 0.3 s to 1.95 s; the sweep and the ping are gone by 2.6 s
    ring = anims(".draw.ring")["draw"]
    assert ring["delay"] == 0.3
    pop = anims(".pop")["pop"]
    assert abs(pop["delay"] + pop["duration"] - 1.95) < 1e-9
    sweep, ping = anims(".sweep")["sweep"], anims(".ping")["ping"]
    assert sweep["delay"] + sweep["duration"] <= 2.6 and ping["delay"] + ping["duration"] <= 2.6
    assert sweep["fill"] == "both" and ping["fill"] is None
    assert kf["sweep"]["100%"]["opacity"] == "0" and kf["ping"]["to"]["opacity"] == "0"
    # the status words and the wordmark
    assert anims(".st1")["vanish"]["delay"] == 2.0 and anims(".st3")["appear"]["delay"] == 3.1
    word = anims(".word", exact=False)
    assert word["fade"]["delay"] == 1.45
    assert anims(".tagline")["rise"]["delay"] == 0.3 and anims(".corner")["fade"]["delay"] == 2.4
    # the boot log types 0.35 s per line, 0.25 s apart; line 1 at 0.15 s
    bl = anims(".bl", exact=False)["type"]
    assert bl["duration"] == 0.35 and bl["steps"] == 72 and bl["fill"] == "forwards"
    assert secs(rs["html.splash .scene .bl:nth-child(1)"]["animation-delay"]) == 0.15
    for k in range(2, 6):
        assert abs(secs(rs[f"html.splash .scene .bl:nth-child({k})"]["animation-delay"]) - (k - 2) * 0.25) < 1e-9, k


def test_at3_wordmark_letters_resolve_in_order():
    rs = dict(rules(splash_css()))
    ends = []
    for k in range(1, 10):
        d = rs[f"html.splash .scene .g:nth-child({k})"]
        g = anim(d["animation"])
        assert g["name"] == "glyph" and g["duration"] == 0.06 and g["delay"] == 1.45 and g["steps"] == 1, k
        n = int(re.search(r"\s(\d+)\s*$", " " + d["animation"]).group(1))
        ends.append(g["delay"] + g["duration"] * n)
    assert ends == sorted(ends) and 1.5 <= ends[0] <= 1.6 and 2.25 <= ends[-1] <= 2.35


def test_m1_boot_log_lines_are_contiguous():
    """Work review M1: the source indentation between the log's children must not render as blank lines: the
    whitespace rule sits on the lines and the prompt, never on the log, and the log holds only lines and the prompt."""
    rs = dict(rules(splash_css()))
    assert "white-space" not in rs["html.splash .scene .log"]
    assert rs["html.splash .scene .bl"]["white-space"] == "pre"
    assert rs["html.splash .scene .prompt"]["white-space"] == "pre"
    assert not any("white-space" in d for s, d in rs.items() if s.strip().endswith(".log"))
    html = index()
    start = html.index('<div class="log" id="splash-log"')
    log = html[start:html.index('<div class="corner"', start)]
    inner = log[log.index(">") + 1:log.rindex("</div>")]
    assert set(re.findall(r'<div class="([\w ]+)"', inner)) == {"bl", "prompt"}          # no other element child
    assert inner.count("<div") == 2 and inner.count("</div>") == 2
    assert re.sub(r"<div.*?</div>", "", inner, flags=re.S).strip() == ""                 # nothing but whitespace between


def test_m1_every_element_rule_is_scoped_to_the_overlay():
    """Work review m1: while html.splash is set no splash rule may restyle a workbench element: every selector part is
    `html.splash(-reduced) .scene …` or names the overlay itself; the base and reduced blocks use the same scoping."""
    base, reduced = [], []
    for sel, d in rules(splash_css()):
        for part in (p.strip() for p in sel.split(",")):
            subject = part.split()[-1].split(":")[0]
            if subject == "#splash":
                assert part == "html.splash #splash", part
                continue
            m = re.fullmatch(r"html\.splash(-reduced)? \.scene(\.exit)?(?: [.a-z][\w.:()-]*)*", part)
            assert m, part                                     # classes under .scene only: no id, no bare element
            (reduced if m.group(1) else base).append(part)
    assert len(base) >= 40 and len(reduced) >= 10
    # the classes the workbench also uses appear only in those scoped selectors (never bare, never in a keyframe)
    plain = KEYFRAMES.sub("", splash_css())
    for cls in (".log", ".prompt", ".status", ".hint", ".word", ".open", ".mark", ".scan", ".rule", ".corner", ".progress", ".g"):
        for m in re.finditer(re.escape(cls) + r"(?![\w-])", plain):
            selector = plain[:m.start()].rsplit("}", 1)[-1]
            assert "{" not in selector and " .scene" in selector, (cls, selector.strip()[-60:])


# ---------------------------------------------------------------------------------------------- AT4 (CSS half)
def test_at4_hidden_without_the_html_class():
    assert re.search(r"(?:^|\})\s*#splash\s*\{\s*display:\s*none;?\s*\}", app_css())
    shows = [(s, d) for s, d in rules(splash_css()) if d.get("display") not in (None, "none") and s.split()[-1] == "#splash"]
    assert shows and all(s.startswith("html.splash ") for s, _ in shows)
    assert "#splash" not in app_css().replace("#splash { display: none; }", "")


# ---------------------------------------------------------------------------------------------- AT6 (route contract)
def test_at6_start_route_keys_unchanged(gui):
    st, d = gui.jget("/api/start")
    assert st == 200 and set(d) == {"version", "doctor", "key_set", "warning", "plan_first"}
    assert isinstance(d["version"], str) and isinstance(d["doctor"], str) and isinstance(d["key_set"], bool)


DEP = re.compile(r"^ {2}(yes|no) +([A-Za-z_][\w.-]*)(?: +(\S+))?\s*$")          # splash.js's DEP and PLUG, ported
PLUG = re.compile(r"^ {2}(\S+) +(\S+) +(\d[\w.+-]*)(?: .*)?$")


def test_at6_live_doctor_has_the_fixture_shape(lens, tmp_path):
    """Work review m5: the live `mll doctor` capture, through the route's own view (`App.start`, a real Runner on a
    temporary home and catalogue), has the shape the fixture and splash.js's parser expect: both section headers, a
    numpy line, and `  loaded   gui <version>`; a format change fails here, not as fewer boot lines."""
    import mll_gui
    from mll_gui import jobs
    env = {**os.environ, "MODELLENS_DB": os.path.abspath(str(lens.store.path))}      # MODELLENS_HOME: conftest's temp
    env.pop("MODELLENS_API_KEY", None)
    app = server.App(lens, runner=jobs.Runner(env=env, cwd=str(tmp_path)))
    d = app.start()
    assert set(d) == {"version", "doctor", "key_set", "warning", "plan_first"} and d["key_set"] is False
    text = d["doctor"]
    assert text.startswith("Dependencies:\n") and "\nPlugins:\n" in text
    deps, plugins, section = {}, [], None
    for line in text.splitlines():
        if line == "Dependencies:":
            section = "deps"
        elif line == "Plugins:":
            section = "plugins"
        elif section == "deps" and DEP.match(line):
            m = DEP.match(line)
            deps[m[2]] = (m[1], m[3] or "")
        elif section == "plugins" and PLUG.match(line):
            m = PLUG.match(line)
            plugins.append((m[1], m[2], m[3]))
    assert deps["numpy"][0] == "yes" and re.fullmatch(r"\d+(\.\d+)+", deps["numpy"][1])
    assert "torch" in deps
    assert ("loaded", "gui", mll_gui.__version__) in plugins
    assert all(p[0] == "loaded" for p in plugins) and len(plugins) >= 2
    fixture = (Path(__file__).parent / "fixtures" / "doctor-v090.txt").read_text()
    # the same plugins; the order is entry_points() iteration order (unsorted, per machine), so compared sorted (m6)
    assert sorted(re.findall(r"^  loaded   (\S+)", fixture, re.M)) == sorted(p[1] for p in plugins)


def test_at6_doctor_fixture_carries_no_local_path():
    text = (Path(__file__).parent / "fixtures" / "doctor-v090.txt").read_text()
    assert text.startswith("Dependencies:\n") and "\nPlugins:\n" in text
    assert "/Users/" not in text and "site-packages" not in text and "/private/" not in text and "/tmp/" not in text
    assert "<checkout>/plugins/mll-gui/mll_gui/__init__.py" in text


# ---------------------------------------------------------------------------------------------- AT7 new-file statics
def test_at7_splash_js_statics():
    js = (STATIC / "splash.js").read_text()
    for word in (*FORBIDDEN, "fetch(", "localStorage", "cookie", "XMLHttpRequest", "indexedDB", "requestAnimationFrame",
                 "createTextNode", "href", "innerText", "insertAdjacentText"):
        assert word not in js, word
    assert 'typeof module !== "undefined"' in js and 'typeof window !== "undefined"' in js
    assert 'typeof document !== "undefined"' in js
    assert "textContent" in js and "createElement" in js and "sessionStorage" in js and "mll-gui.splash" in js
    assert "startInflight" in js and "M.api(" in js and "performance" in js
    assert "stopPropagation" in js and "preventDefault" in js
    assert re.search(r"\beval\b", js) is None and re.search(r"\bFunction\s*\(", js) is None


def test_at7_head_order_and_the_overlay_first_in_body():
    html = index()
    head = re.search(r"<head>(.*?)</head>", html, re.S).group(1)
    tags = re.findall(r'<script\b[^>]*>|<link rel="stylesheet"[^>]*>', head)
    assert tags[:4] == ['<script src="/theme.js">', '<script src="/splash.js">', '<link rel="stylesheet" href="/app.css">',
                        '<link rel="stylesheet" href="/splash.css">']
    assert tags[4] == '<link rel="stylesheet" href="/probe3d.css">'          # 0.52.0: the 3D skin's styles
    assert tags[5] == '<link rel="stylesheet" href="/skinhost.css">'         # 0.55.0: the app skins' frame and dock
    assert all(t.endswith(" defer>") for t in tags[6:]) and len(tags) == 6 + len(server.SCRIPTS)
    first = re.search(r"<body>\s*(<[^>]+>)", html).group(1)
    assert first == '<div id="splash" role="dialog" aria-modal="true" aria-label="ModelLens is starting" tabindex="-1">'
    assert html.count('id="splash"') == 1
    block = html[html.index('<div id="splash"'):html.index('<header id="top">')]
    buttons = re.findall(r"<button\b[^>]*>[^<]*", block)
    assert len(buttons) == 1 and 'type="button"' in buttons[0] and 'id="splash-open"' in buttons[0]
    assert buttons[0].endswith(">Open workbench ↵")
    assert block.count('aria-hidden="true"') >= 6
    assert re.search(r'<h1\b[^>]*aria-label="ModelLens"', block) and 'class="scene"' in block
    assert re.sub(r"<[^>]+>", "", re.search(r"<h1\b[^>]*>(.*?)</h1>", block, re.S).group(1)).strip() == "ModeLLens"
    assert len(re.findall(r'class="g key"', block)) == 3 and len(re.findall(r'class="g(?: key)?"', block)) == 9
    assert block.count("<span></span>") == 24                              # the token dots
    assert 'id="splash-log"' in block and 'id="splash-prompt"' in block and 'id="splash-host"' in block
    assert "<style" not in block.lower() and re.search(r"\sstyle\s*=", block) is None and re.search(r"\son[a-z]+\s*=", block) is None
    for word in ("http", "xmlns", "<script", "<img", "<a "):
        assert word not in block, word
    assert "identify AI models from weights or live chat APIs" in block
    assert "Apache-2.0 · local only" in block and "any key to skip" in block


def test_at7_splash_css_statics():
    text = splash_css()
    assert "var(" not in text and "@import" not in text and "url(" not in text and "@media" not in text
    assert "color-scheme: dark" in text
    for colour in ("#0F1720", "#16212D", "#F2A541", "#C9CFD8", "#F4F3EE"):
        assert colour in text, colour


def test_at7_load_order_for_node_tests():
    load = (Path(__file__).parent / "js" / "load.js").read_text()
    assert re.search(r'ORDER\s*=\s*\[\s*"theme\.js",\s*"splash\.js",\s*"core\.js"', load)


def test_at7_advanced_start_page_joins_an_inflight_start_call():
    # 0.23.0 (review M1): the start page is the Status page; it and keySet take the one reply through
    # header.js's startShared, which is splash.js's startInflight whenever that exists (test_v0230 checks the rest)
    adv = (STATIC / "advanced.js").read_text()
    body = re.search(r"async function showStatus\(container\)\s*\{(.*?)\n\}", adv, re.S).group(1)
    assert "startReply()" in body
    assert "M.header.startShared(M)" in adv and 'api("GET", "/api/start")' in adv
