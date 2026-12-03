# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A6 of core 0.31.1: without mll-aa every `mll refdata` command and the price check give 0.31.0's
bytes. The golden was captured from the unchanged 0.31.0 code (tests/refdata_golden_capture.py: frozen clock,
temporary home, in-process models.dev stub, plugins off)."""
from __future__ import annotations

import json

import refdata_golden_capture as gc


# 0.43.7 (F1,; recorded exception like progress-v0.14.0's): the golden's "update-sonnet-conflict" step
# replaces a 12-model models.dev store with a one-model reply, the case F1 now skips; that step and the ones that read
# its result may differ, and only because the update was skipped by the vanish guard. Every other step stays 0.31.0's.
F1_STEPS = {"update-sonnet-conflict", "show-sonnet-conflict", "show-sonnet-conflict-json", "diff-after-conflict",
            "status-after-conflict", "price-check-final"}


def test_a6_refdata_commands_and_price_check_match_v0310():
    want = json.loads(gc.GOLDEN.read_text(encoding="utf-8"))
    got = json.loads(gc.dumps(gc.capture()))
    assert sorted(got) == sorted(want)
    upd = got["update-sonnet-conflict"]
    assert upd["exit"] == 1 and "stored models would go (fewer than half kept): source skipped" in upd["out"], upd
    f1 = json.loads((gc.ROOT / "tests" / "golden" / "refdata-f1-v0.46.1.json").read_text(encoding="utf-8"))
    assert sorted(f1) == sorted(F1_STEPS)
    for step in want:
        if step in F1_STEPS:            # 0.46.1 (backlog 169): pinned to the recomputed baseline, never skipped
            assert got[step] == f1[step], step
            continue
        assert got[step] == want[step], step
