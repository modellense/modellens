# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.2.2 (plan v0.24.1): the favicon and the header wordmark. CSP unchanged; no inline style."""
import re
from pathlib import Path

import pytest

from mll_gui import server

STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"
BRAND = Path(__file__).resolve().parents[3] / "assets" / "brand"


def test_favicon_is_byte_identical_to_the_brand_asset():
    assert (STATIC / "mll-favicon.svg").read_bytes() == (BRAND / "mll-favicon.svg").read_bytes()


def test_only_the_favicon_is_shipped():
    """CON D1: the 32 px header image is the favicon (brand rule: 32 px and below); no unused mark is served."""
    assert sorted(p.name for p in STATIC.glob("*.svg")) == ["mll-favicon.svg"]


def test_favicon_route_and_headers(gui):
    st, hs, body = gui.get("/mll-favicon.svg")
    assert st == 200 and body == (STATIC / "mll-favicon.svg").read_bytes()
    assert hs["content-type"] == "image/svg+xml"
    assert hs["x-content-type-options"] == "nosniff"
    assert hs["content-security-policy"] == server.CSP == \
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    for k, v in server.HEADERS.items():
        assert hs[k.lower()] == v


@pytest.mark.parametrize("path", ["/../mll-favicon.svg", "/%2e%2e/mll-favicon.svg", "/static/mll-favicon.svg",
                                  "/mll-favicon.svg/", "/MLL-FAVICON.SVG", "/mll-favicon.svg%00",
                                  "/..%2fmll-favicon.svg", "/mll-mark-dark.svg", "/x/../mll-favicon.svg"])
def test_favicon_traversal_refused(gui, path):
    st, hs, body = gui.get(path)
    assert st == 404, path
    assert hs["content-security-policy"] == server.CSP


def test_index_icon_link_and_header():
    html = (STATIC / "index.html").read_text()
    assert '<link rel="icon" href="/mll-favicon.svg" type="image/svg+xml">' in html
    assert "<title>ModelLens workbench</title>" in html
    header = re.search(r'<header id="top">(.*?)</header>', html, re.S).group(1)
    img = re.search(r"<img\b[^>]*>", header).group(0)
    assert 'src="/mll-favicon.svg"' in img and 'alt=""' in img
    assert 'width="32"' in img and 'height="32"' in img
    word = re.sub(r"<[^>]+>", "", re.search(r'<span class="wordmark">(.*?)</span>\s*</button>\s*</h1>', header, re.S).group(1))   # 0.13.0: inside the replay button
    assert word == "ModeLLens"
    accents = re.findall(r'<span class="mll">([^<]*)</span>', header)
    assert accents == ["M", "L", "L"]
    assert 'aria-label="ModelLens"' in header        # the plain name for assistive technology


def test_css_has_the_brand_classes():
    css = (STATIC / "app.css").read_text()
    for needle in (".wordmark", ".mll", "#B4690E", "#F2A541", "#0F1720", "#C9CFD8", "Space Grotesk", "JetBrains Mono"):
        assert needle in css, needle
    # 0.9.0 (owner D3, plan S6; AT0 amends the 0.2.2 "no font file" rule): the two families ship as local woff2 files:
    # exactly four @font-face rules, url() only to the served font files, nothing fetched from elsewhere
    assert css.count("@font-face") == 4
    assert re.findall(r"url\(([^)]*)\)", css) == ['"/SpaceGrotesk-Regular.woff2"', '"/SpaceGrotesk-Bold.woff2"',
                                                 '"/JetBrainsMono-Regular.woff2"', '"/JetBrainsMono-SemiBold.woff2"']
    assert sorted(p.name for p in STATIC.glob("*.woff2")) == sorted(server.FONTS)
