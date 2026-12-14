# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A6 of core 0.31.1: without mll-aa every `mll refdata` command and the price check give 0.31.0's
bytes. The golden was captured from the unchanged 0.31.0 code (tests/refdata_golden_capture.py: frozen clock,
temporary home, in-process models.dev stub, plugins off)."""
from __future__ import annotations

import json
import re

import refdata_golden_capture as gc


# 0.43.7 (F1,; recorded exception like progress-v0.14.0's): the golden's "update-sonnet-conflict" step
# replaces a 12-model models.dev store with a one-model reply, the case F1 now skips; that step and the ones that read
# its result may differ, and only because the update was skipped by the vanish guard. Every other step stays 0.31.0's.
F1_STEPS = {"update-sonnet-conflict", "show-sonnet-conflict", "show-sonnet-conflict-json", "diff-after-conflict",
            "status-after-conflict", "price-check-final"}


# 0.54.0 (recorded exception): `refdata show` gains `inputs:`/`outputs:` lines and `mll show`
# an `inputs:` line from models.dev's modalities (the shipped snapshot and the stub's trimmed record carry them). The
# cut helper drops exactly those lines from text output before the comparison; the golden files are unchanged, `--json`
# documents are compared whole, and a step may differ only by such lines.
INPUT_LINES = re.compile(r"^  (?:inputs|outputs): [^\n]*\n", re.M)


# 0.60.0 (recorded exception): plan documents gain a top-level `needs_confirm` (last key); cut before the comparison
NEEDS_CONFIRM = re.compile(r',\n  "needs_confirm": (?:true|false)\n}')


# after 0.60.0 (recorded exception): creators.yaml gained five ByteDance rows read on 2026-12-14, so the
# creators footer's date (the newest read date in the file) and the creators counts moved; exactly these texts are put
# back before the comparison, the golden files are unchanged.
CREATORS_ADDED = (
    ("creator's pricing page) (Apache-2.0), read 2026-12-14", "creator's pricing page) (Apache-2.0), read 2026-11-26"),
    ("; 26 models, 28 prices; last ok", "; 21 models, 23 prices; last ok"),
    ('"models": 26,\n      "prices": 28,', '"models": 21,\n      "prices": 23,'),
)


def _undo(steps: dict) -> dict:
    """The steps with CREATORS_ADDED put back in every command's output."""
    seen, out = set(), {}
    for step, v in steps.items():
        if isinstance(v, dict) and isinstance(v.get("out"), str):
            text = v["out"]
            for new, old in CREATORS_ADDED:
                if new in text:
                    seen.add(new)
                    text = text.replace(new, old)
            v = {**v, "out": text}
        out[step] = v
    assert len(seen) == len(CREATORS_ADDED)         # the exception is exercised
    return out


def cut_inputs(steps: dict) -> tuple[dict, int]:
    """(steps with the 0.54.0 input lines cut from every text output, how many lines were cut)."""
    out, n = {}, 0
    for step, v in steps.items():
        if isinstance(v, dict) and isinstance(v.get("out"), str) and "--json" not in (v.get("argv") or []):
            text, k = INPUT_LINES.subn("", v["out"])
            v, n = {**v, "out": text}, n + k
        elif isinstance(v, dict) and isinstance(v.get("out"), str):
            v = {**v, "out": NEEDS_CONFIRM.sub("\n}", v["out"])}
        out[step] = v
    return out, n


def test_a6_refdata_commands_and_price_check_match_v0310():
    want = json.loads(gc.GOLDEN.read_text(encoding="utf-8"))
    got, cut = cut_inputs(_undo(json.loads(gc.dumps(gc.capture()))))
    assert cut >= 3                     # the exception is exercised (refdata show and mll show print the lines)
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
