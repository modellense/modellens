# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.42.0: the "?" help tip reads in both themes (accent on the selection fill, accent
border), from app.css's own palette values. Nothing is sent."""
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


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_at2_help_tip_is_visible(theme):
    rule = re.search(r"^\.help-tip \{(.*?)\}", CSS, re.M | re.S).group(1)
    assert "color: var(--accent)" in rule and "background: var(--sel)" in rule and "solid var(--accent)" in rule
    assert contrast(colour("accent", theme), colour("sel", theme)) >= 4.5
    assert contrast(colour("accent", theme), colour("bg", theme)) >= 3
    over = re.search(r"^\.help-tip:hover, \.help-tip:focus-visible \{(.*?)\}", CSS, re.M | re.S).group(1)
    assert "background: var(--accent)" in over and "color: var(--bg)" in over
    assert contrast(colour("bg", theme), colour("accent", theme)) >= 4.5
