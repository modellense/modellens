# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.44.0: the star map, the path and Focus read in both themes (each link kind's colour
against the page background, as non-text graphics: ≥ 3:1), and the new rules use existing tokens only. Page side:
tests/js/v0440.test.js. Nothing is sent."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = (Path(__file__).resolve().parents[1] / "mll_gui" / "static" / "app.css").read_text(encoding="utf-8")


def colour(token: str, theme: str) -> str:
    m = re.search(rf"--{token}: light-dark\((#[0-9a-fA-F]{{6}}), (#[0-9a-fA-F]{{6}})\)", CSS)
    return m.group(1 if theme == "light" else 2)


def contrast(a: str, b: str) -> float:
    def lum(c):
        v = [int(c[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        v = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def rule(selector: str) -> str:
    m = re.search(r"^" + re.escape(selector) + r" \{(.*?)\}", CSS, re.M | re.S)
    assert m, selector
    return m.group(1)


KINDS = {"address": "brand-accent", "network": "accent", "nameservers": "muted"}   # holders are the arcs (review M5)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_star_kinds_read_on_the_page(theme):
    seen = set()
    for kind, token in KINDS.items():
        assert f"stroke: var(--{token})" in rule(f".ep-star .star-spoke.k-{kind}" + (", .ep-star .star-spoke.k-other" if kind == "nameservers" else ""))
        assert contrast(colour(token, theme), colour("bg", theme)) >= 3, (kind, theme)
        seen.add(token)
    assert len(seen) == len(KINDS)                       # one colour per kind (dash patterns as well, for colour blindness)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_path_and_focus_rules(theme):
    seg = rule(".map-svg .paths .path-seg")
    assert "stroke: var(--brand-accent)" in seg and "fill: none" in seg
    assert contrast(colour("brand-accent", theme), colour("bg", theme)) >= 3
    assert "opacity" in rule(".map-svg.holding .node:not(.held), .map-svg.holding .cnode:not(.held)")
    assert "opacity" in rule(".map-svg.pathing .node:not(.onpath), .map-svg.pathing .cnode:not(.onpath)")


def test_new_rules_use_existing_tokens_only():
    start = CSS.index("/* 0.44.0")
    defined = set(re.findall(r"--([a-z0-9-]+):", CSS[:start]))
    used = set(re.findall(r"var\(--([a-z0-9-]+)", CSS[start:]))
    assert used <= defined, used - defined
    assert not re.search(r"--[a-z0-9-]+:", CSS[start:])  # no new custom property (the palette pins stay)


def test_hover_lights_through_focus_and_path():
    # W1: under Focus or a drawn path, hover's lit neighbourhood still shows (a later, more specific rule wins)
    lit = rule(".map-svg.holding.focusing .node.lit, .map-svg.holding.focusing .cnode.lit, "
               ".map-svg.pathing.focusing .node.lit, .map-svg.pathing.focusing .cnode.lit")
    assert "opacity: 1" in lit
    edge = rule(".map-svg.holding.focusing .edge.lit, .map-svg.pathing.focusing .edge.lit")
    assert "stroke-opacity: 1" in edge
    assert CSS.index(".map-svg.holding.focusing .node.lit") > CSS.index(".map-svg.holding .node:not(.held)")
