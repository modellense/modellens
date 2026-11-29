# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-modify 0.1.4's `-p`/`--params` parser, verbatim (plan mll-gui 0.2.0 §3.7).

Kept only for the parser comparison (work review R4): the product no longer calls it. After revision M4 the Advanced
routes refuse `modify --apply`, and the Modify flows answer 409 without mll-modify's read accessor, so nothing decodes
params under 0.1.4. `scripts/field_trial.py` and `tests/test_modify_flows.py` compare it with 0.1.4's code from its tag
and with the 0.1.5 accessor's `parse_params` (the CLI's own function) on a corpus. Do not wire it back into a flow."""
from __future__ import annotations

import json


def parse_params(params: str, sets: tuple[str, ...]) -> dict:
    out = json.loads(params)
    for s in sets:
        k, _, v = s.partition("=")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out
