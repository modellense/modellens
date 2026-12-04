# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.21.3 (core 0.48.1): the automatic keyless check only for openai/anthropic (backlog 196: the other styles
have none, so their Plan goes straight on), and the keyless result read with the plan's style (backlog 200, 0.48.0
)."""
from __future__ import annotations

from pathlib import Path

import gfix
import pytest

STATIC = Path(__file__).resolve().parents[1] / "mll_gui" / "static"
SINCE = "1970-01-01T00:00:00+00:00"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client, lens
    gfix.stop(srv)


def test_n1_keyless_result_reads_a_family_profile_only_with_its_style(served):
    app, _, _, lens = served
    base = "https://g.example/v1beta"
    gfix.seed_keyless(lens, base, "gemini-2.5-flash", style="gemini")
    gem = lens.store.find_by_target("endpoint", base, "gemini-2.5-flash", api_style="gemini")
    r = app.reads.keyless_result(base, "gemini-2.5-flash", SINCE, style="gemini")
    assert gem is not None and r is not None and r["profile_id"] == gem.id
    assert app.reads.keyless_result(base, "gemini-2.5-flash", SINCE) is None             # style-less: never a family
    assert app.reads.keyless_result(base, "gemini-2.5-flash", SINCE, style="openai") is None
    gfix.seed_keyless(lens, base, "gemini-2.5-flash")                                     # an openai profile beside it
    assert app.reads.keyless_result(base, "gemini-2.5-flash", SINCE)["profile_id"] != r["profile_id"]


def test_196_both_plan_paths_gate_the_check_on_the_style():
    adv = (STATIC / "advanced.js").read_text()
    assert 'const KEYLESS_STYLES = ["openai", "anthropic"];' in adv
    assert "state.keySet !== false && keylessStyle(values.style)" in adv
    new = (STATIC / "newanalysis.js").read_text()
    assert "keySet !== false && M.advanced.keylessStyle(f.style)" in new
