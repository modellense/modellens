# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A6 of plan mll-aa 0.1.0 (core 0.31.1): without mll-aa every `mll refdata` command and the price check give 0.31.0's
bytes. The golden was captured from the unchanged 0.31.0 code (tests/refdata_golden_capture.py: frozen clock,
temporary home, in-process models.dev stub, plugins off)."""
from __future__ import annotations

import json

import refdata_golden_capture as gc


def test_a6_refdata_commands_and_price_check_match_v0310():
    want = json.loads(gc.GOLDEN.read_text(encoding="utf-8"))
    got = json.loads(gc.dumps(gc.capture()))
    assert sorted(got) == sorted(want)
    for step in want:
        assert got[step] == want[step], step
