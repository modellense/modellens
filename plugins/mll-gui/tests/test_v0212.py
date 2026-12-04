# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.21.2 (core, review m11): the probe form carries the core's seven `--style`
choices (from command_tree, never a GUI list); the chat tab hides files and spoken replies for the new styles."""
from __future__ import annotations

from pathlib import Path

import gfix

STYLES = ["openai", "anthropic", "responses", "gemini", "ollama", "tgi", "llamacpp"]
STATIC = Path(__file__).resolve().parents[1] / "mll_gui" / "static"


def _field(forms, path, name):
    for g in forms:
        for c in g["commands"]:
            if c["path"] == path:
                return {f["name"]: f for f in c["fields"]}[name]
    raise KeyError(path)


def test_style_choices_are_the_core_seven():
    from mll_gui import introspect
    from modellens.plugin_api import known_values
    forms = introspect.forms(gfix.real_tree())
    assert _field(forms, ["probe"], "style")["choices"] == STYLES
    assert known_values()["api_styles"] == STYLES


def test_chat_tab_gates_media_on_the_style():
    src = (STATIC / "tab_chat.js").read_text()
    assert 'const MEDIA_STYLES = ["openai", "anthropic"];' in src
    assert 'hidden: !media' in src and "st.media ?" in src
