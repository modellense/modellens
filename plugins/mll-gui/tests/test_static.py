# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""static files only; no inline script or style; app.js builds the page with textContent/createElement only; no
network asset; the package ships the static files and imports only modellens.plugin_api."""
import re
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "mll_gui"
STATIC = PKG / "static"
# 0.2.0: 0.1.0's list is a subset of this one
FORBIDDEN = ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setTimeout(",
             "setInterval(", "srcdoc", "javascript:", "setTimeout(\"", "createContextualFragment", "DOMParser",
             "setAttribute(\"href\"", ".href =", "location.href =", "outerText", "execCommand"]
FORBIDDEN_010 = ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                 "setTimeout(", "setInterval(", "srcdoc", "javascript:"]


def js_files():
    return sorted(p for p in STATIC.iterdir() if p.suffix == ".js")


def test_static_files_exist_and_are_flat():
    from mll_gui import server
    names = {p.name for p in STATIC.iterdir()}
    assert names >= {"index.html", "app.css", *server.SCRIPTS}
    assert all(p.is_file() for p in STATIC.iterdir())                  # no subfolder (packaging: static/*)
    assert {p.name for p in js_files()} == set(server.SCRIPTS) | set(server.HEAD_SCRIPTS)    # 0.2.3: theme.js
    assert set(FORBIDDEN_010) <= set(FORBIDDEN)


def test_js_has_no_html_sinks():
    for p in js_files():
        js = p.read_text()
        for word in FORBIDDEN:
            assert word not in js, (p.name, word)
        assert re.search(r"\beval\b", js) is None, p.name
        assert re.search(r"\bFunction\s*\(", js) is None, p.name
        assert "href=" not in js.replace(" ", ""), p.name                    # links only through core's okHref
    core = (STATIC / "core.js").read_text()
    assert "textContent" in core and "createElement" in core and "okHref(v)" in core


def test_index_has_no_inline_script_or_style():
    from mll_gui import server
    html = (STATIC / "index.html").read_text()
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html, re.S | re.I)
    assert scripts and all(s.strip() == "" for s in scripts)
    # 0.2.3: the head script(s) first, without defer (they run before the body is parsed), then the deferred ones
    assert re.findall(r"<script\b[^>]*>", html, re.I) == [f'<script src="/{n}">' for n in server.HEAD_SCRIPTS] + \
        [f'<script src="/{n}" defer>' for n in server.SCRIPTS]
    assert "<style" not in html.lower()
    assert re.search(r"\sstyle\s*=", html, re.I) is None
    assert re.search(r"\son[a-z]+\s*=", html, re.I) is None
    assert '<link rel="stylesheet" href="/app.css">' in html


MAP_FRAGMENTS = {"#map-grid", "#map-arrow"}


def test_no_network_assets():
    from mll_gui import server
    for p in STATIC.iterdir():
        if p.suffix == ".woff2":          # 0.9.0: the four embedded fonts, binary; test_v090 pins their bytes
            assert p.name in server.FONTS, p
            continue
        text = p.read_text()
        if p.suffix == ".svg":            # an SVG names its namespace, and nothing else
            text = text.replace('xmlns="http://www.w3.org/2000/svg"', "", 1)
        if p.name == "map.js":            # 0.12.0 (A1): createElementNS's namespace name, once; never fetched
            assert text.count('"http://www.w3.org/2000/svg"') == 1
            text = text.replace('"http://www.w3.org/2000/svg"', "", 1)
        assert re.search(r"https?://", text) is None, p
        assert "//cdn" not in text and "@import" not in text, p
        # 0.9.0: url() only as a served font file, url("/<name>.woff2") (app.css's four @font-face rules); 0.12.0 (A1):
        # or an in-document fragment of map.js's own <defs> (url(#map-grid), url(#map-arrow)), which fetches nothing
        for m in re.finditer(r"url\(([^)]*)\)", text):
            assert m[1] in {f'"/{n}"' for n in server.FONTS} or (p.name == "map.js" and m[1] in MAP_FRAGMENTS), (p, m[0])


def test_plugin_imports_only_plugin_api():
    for p in PKG.rglob("*.py"):
        for m in re.finditer(r"^\s*(?:from|import)\s+(modellens[\w.]*)", p.read_text(), re.M):
            assert m.group(1) == "modellens.plugin_api", (p, m.group(1))


def test_standard_library_only():
    allowed = {"__future__", "html", "http", "json", "subprocess", "threading", "secrets", "webbrowser", "urllib",
               "shlex", "signal", "os", "sys", "time", "re", "datetime", "pathlib", "collections", "dataclasses",
               "typing", "socketserver", "socket", "contextlib", "importlib", "click", "modellens", "errno", "io",
               "selectors", "mimetypes", "itertools", "functools", "copy", "hmac", "math", "errno", "atexit", "shutil",
               "tempfile", "hashlib", "stat",
               "unicodedata",          # 0.55.0: a skin's texts hold no control or direction characters
               "base64", "binascii",   # 0.14.0: the attach route decodes base64
               "ipaddress"}            # 0.17.0: /api/endpoint-host?url= answers a private IP literal "local server"
    for p in PKG.rglob("*.py"):
        for m in re.finditer(r"^\s*(?:from\s+([\w.]+)\s+import\b|import\s+([\w.]+))", p.read_text(), re.M):
            mod = m.group(1) or m.group(2)
            assert mod.startswith(".") or mod.split(".")[0] in allowed, (p, mod)


def test_no_construction_of_lens_or_store():
    """Revision m12: reads use only the `gui` command's lens (pass_obj); never a new ModelLens or Store."""
    for p in PKG.rglob("*.py"):
        text = p.read_text()
        assert "ModelLens(" not in text and "Store(" not in text, p


def test_no_sleep_loops():
    for p in PKG.rglob("*.py"):
        assert "time.sleep" not in p.read_text() and "sleep(" not in p.read_text(), p
