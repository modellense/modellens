# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.24.1 (plan v0.24.1): the ModeLLens banner and the brand assets.

brand.py is the one source of the banner; the files in assets/brand/ are the reference the owner approved. The test
reads the files; brand.py never does."""
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from modellens import brand

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "brand"
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _asset(name: str) -> str:
    return (ASSETS / f"mll-banner-{name}.txt").read_bytes().decode("ascii")


@pytest.mark.parametrize("tier,width", [("wide", 94), ("standard", 80), ("narrow", 50)])
def test_plain_render_equals_the_asset_file(tier, width):
    assert brand.tier(width) == tier
    assert brand.render(width, color=None) == _asset(tier)


@pytest.mark.parametrize("width,tier", [(40, "narrow"), (59, "narrow"), (60, "standard"), (93, "standard"),
                                        (94, "wide"), (200, "wide"), (0, "standard"), (None, "standard"),
                                        (-1, "standard")])
def test_tier_boundaries(width, tier):
    assert brand.tier(width) == tier


def test_banner_files_shape():
    for name, rows, cols in (("wide", 17, 93), ("standard", 17, 58), ("narrow", 1, 14)):
        text = _asset(name)
        assert text.endswith("\n") and not text.endswith("\n\n")
        lines = text[:-1].split("\n")
        assert len(lines) == rows and max(map(len, lines)) == cols
        assert all(ln == ln.rstrip() for ln in lines)
        assert text.isascii()


def test_lens_identical_in_wide_and_standard():
    w = _asset("wide").split("\n")[:17]
    s = _asset("standard").split("\n")[:17]
    assert [r[:36].rstrip() for r in w] == [r[:36].rstrip() for r in s]
    assert all(len(r) <= 36 for r in brand.LENS)


def _accented(text: str) -> set:
    """(row, col) of every character printed inside an amber span, 0-based."""
    cells, row, col, on = set(), 0, 0, False
    i = 0
    while i < len(text):
        m = ANSI.match(text, i)
        if m:
            on = m.group(0) != brand.RESET
            i = m.end()
            continue
        ch = text[i]
        if ch == "\n":
            row, col = row + 1, 0
        else:
            if on:
                cells.add((row, col))
            col += 1
        i += 1
    return cells


def _expected_lens():
    # innermost arc `.---.` (row 7), `(` `)` (row 8), the two `'` (row 9), centre `o` (row 8); 0-based rows
    return {(6, c) for c in range(14, 19)} | {(7, 13), (7, 19), (7, 16)} | {(8, 14), (8, 18)}


def test_wide_colour_spans():
    out = brand.render(120, color="256")
    assert ANSI.sub("", out) == _asset("wide")
    rows = _asset("wide").split("\n")
    mll = set()
    for r in range(5, 9):                          # rows 6-9: letter blocks start at column 41 (index 40)
        for start, width in ((40, 8), (40 + 24, 6), (40 + 31, 6)):    # M, L, L
            mll |= {(r, c) for c in range(start, start + width) if c < len(rows[r]) and rows[r][c] != " "}
    assert _accented(out) == _expected_lens() | mll


def test_standard_colour_spans():
    out = brand.render(80, color="256")
    assert ANSI.sub("", out) == _asset("standard")
    assert _accented(out) == _expected_lens() | {(5, 40), (5, 48), (5, 50)}


def test_narrow_colour_spans():
    out = brand.render(40, color="truecolor")
    assert ANSI.sub("", out) == _asset("narrow")
    assert _accented(out) == {(0, 1), (0, 5), (0, 9), (0, 10)}


def test_colour_codes():
    assert "\x1b[38;5;215m" in brand.render(80, color="256")
    assert "\x1b[38;2;242;165;65m" in brand.render(80, color="truecolor")
    assert "\x1b" not in brand.render(80, color=None)


def test_colour_mode_from_environment():
    class Tty:
        def isatty(self):
            return True

    class Pipe:
        def isatty(self):
            return False
    assert brand.color_mode(Tty(), {}) == "256"
    assert brand.color_mode(Tty(), {"COLORTERM": "truecolor"}) == "truecolor"
    assert brand.color_mode(Tty(), {"COLORTERM": "24bit"}) == "truecolor"
    assert brand.color_mode(Tty(), {"NO_COLOR": "1"}) is None
    assert brand.color_mode(Tty(), {"NO_COLOR": ""}) is None        # D5: "unset", taken literally
    assert brand.color_mode(Pipe(), {"COLORTERM": "truecolor"}) is None


def test_brand_never_reads_files_or_formats_the_banner():
    src = Path(brand.__file__).read_text()
    for word in ("open(", "read_text", "read_bytes", ".format(", "importlib.resources", "__file__", "% ("):
        assert word not in src, word


def test_wordmark_letters_are_separate_blocks():
    assert [ch for ch, _ in brand.WIDE_LETTERS] == list("ModeLLens")
    assert all(len(rows) == 4 and len({len(r) for r in rows}) == 1 for _, rows in brand.WIDE_LETTERS)


# ---------------------------------------------------------------- SVG safety
SVGS = sorted(ASSETS.glob("*.svg"))


def test_all_five_svgs_present():
    assert {p.name for p in SVGS} == {"mll-mark-dark.svg", "mll-mark-light.svg", "mll-lockup-dark.svg",
                                      "mll-lockup-light.svg", "mll-favicon.svg"}


@pytest.mark.parametrize("path", SVGS, ids=lambda p: p.name)
def test_svg_is_safe(path):
    text = path.read_text(encoding="utf-8")
    root = ET.fromstring(text)                     # well-formed
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    allowed = {"svg", "circle", "line", "path", "rect", "text", "tspan"}
    for el in root.iter():
        tag = el.tag.split("}")[-1]
        assert tag in allowed, tag                 # no script, foreignObject, image, use, style
        for k, v in el.attrib.items():
            name = k.split("}")[-1].lower()
            assert not name.startswith("on") and name not in ("href", "style", "src"), k
            assert "url(" not in v and "javascript:" not in v.lower(), (k, v)
    assert text.count("http://") == 1 and 'xmlns="http://www.w3.org/2000/svg"' in text
    assert "<!DOCTYPE" not in text and "<!ENTITY" not in text
