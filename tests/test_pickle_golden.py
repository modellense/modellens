# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Golden files written by the real torch.save (see scripts/make_golden_checkpoints.py)."""
import json
from pathlib import Path

import pytest

from modellens.detectors import pickle_safe

GOLDEN = Path(__file__).parent / "golden"
DTYPES = {"torch.float32": "F32", "torch.float16": "F16", "torch.bfloat16": "BF16", "torch.int64": "I64",
          "torch.float64": "F64", "torch.int32": "I32", "torch.int16": "I16", "torch.int8": "I8", "torch.uint8": "U8",
          "torch.bool": "BOOL"}

pytestmark = pytest.mark.skipif(not (GOLDEN / "expected.json").exists(),
                                reason="no golden checkpoints: run scripts/make_golden_checkpoints.py with torch")


def test_golden_checkpoints_match_torch():
    spec = json.loads((GOLDEN / "expected.json").read_text())
    for name, tensors in spec["files"].items():
        info = pickle_safe.read_checkpoint(GOLDEN / name)
        assert info.unsafe_globals == [], (name, info.unsafe_globals)
        got = {k: {"shape": list(t.shape), "dtype": t.dtype} for k, t in info.tensors.items()}
        want = {k: {"shape": v["shape"], "dtype": DTYPES.get(v["dtype"], v["dtype"])} for k, v in tensors.items()}
        assert got == want, name
