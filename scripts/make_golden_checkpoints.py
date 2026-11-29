#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Create golden PyTorch checkpoints with the real torch.save (run where torch is installed):

    uv run --with torch python scripts/make_golden_checkpoints.py

Writes tests/golden/*.pt plus expected.json. tests/test_pickle_golden.py then checks that
ModelLens' non-executing reader recovers exactly what torch wrote. Commit the files.
v0.10.0: also views (transposed, shared storage at offsets, stride-0 expand, 0-d, empty), every dtype forensics
reads, tied weights, Parameters, and a pickled nn.Module (refused by forensics); for each readable file the
expected values are written next to it as <name>.expected.safetensors (contiguous copies, read without torch).
"""
import json
import sys
from pathlib import Path

try:
    import torch
except ImportError:
    sys.exit("needs torch: uv run --with torch python scripts/make_golden_checkpoints.py")

out = Path(__file__).resolve().parents[1] / "tests" / "golden"
out.mkdir(parents=True, exist_ok=True)
torch.manual_seed(0)
sd = {"conv.weight": torch.randn(8, 4, 3), "conv.bias": torch.randn(8), "fc.weight": torch.randn(5, 8).half(),
      "fc.bias": torch.randn(5).bfloat16(), "steps": torch.tensor(7)}
expected = {}


def record(name, d):
    expected[name] = {k: {"shape": list(v.shape), "dtype": str(v.dtype)} for k, v in d.items()}


torch.save(sd, out / "zip_state_dict.pt")
record("zip_state_dict.pt", sd)
torch.save(sd, out / "legacy_state_dict.pt", _use_new_zipfile_serialization=False)
record("legacy_state_dict.pt", sd)
torch.save({"state_dict": sd, "epoch": 3}, out / "nested.ckpt")
record("nested.ckpt", {f"state_dict.{k}": v for k, v in sd.items()})
lin = torch.nn.Linear(4, 2)
torch.save(lin.state_dict(), out / "module.bin")
record("module.bin", dict(lin.state_dict()))
# ---- v0.10.0: values for forensics (CheckpointIndex) ---------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np  # noqa: E402

from modellens import tensorio  # noqa: E402

base = torch.arange(12, dtype=torch.float32) * 0.5
m = torch.randn(3, 5)
views = {"transposed": m.t(), "first": base[2:5], "second": base[5:11].view(2, 3), "expand": torch.randn(3).expand(4, 3),
         "scalar": torch.tensor(3.5), "empty": torch.empty(0, 4)}
dtypes = {"f32": torch.randn(2, 3), "f64": torch.randn(2, 3, dtype=torch.float64), "f16": torch.randn(2, 3).half(),
          "bf16": torch.randn(2, 3).bfloat16(), "i64": torch.arange(6).view(2, 3), "i32": torch.arange(6, dtype=torch.int32),
          "i16": torch.arange(-3, 3, dtype=torch.int16), "i8": torch.arange(-3, 3, dtype=torch.int8),
          "u8": torch.arange(6, dtype=torch.uint8), "bool": torch.tensor([True, False, True]),
          "f16_t": torch.randn(3, 4).half().t(), "bf16_t": torch.randn(3, 4).bfloat16().t()}
emb = torch.randn(10, 4)
tied = {"model.embed.weight": emb, "lm_head.weight": emb}
lin = torch.nn.Linear(4, 2)
params = dict(lin.named_parameters())
values = {"views.pt": views, "dtypes.pt": dtypes, "tied.bin": tied, "params.pt": params, "zip_state_dict.pt": sd}
for name, d in values.items():
    if name != "zip_state_dict.pt":
        torch.save(d, out / name)
        record(name, d)
    arrays, kinds = {}, {}
    for k, v in d.items():
        v = v.detach().contiguous()
        if v.dtype == torch.bfloat16:
            arrays[k], kinds[k] = v.float().numpy(), "BF16"
        else:
            arrays[k] = v.numpy().copy()
    tensorio.save(out / f"{name}.expected.safetensors", arrays, dtypes=kinds)
torch.save(lin, out / "whole_module.pt")      # pickles torch.nn.modules.linear.Linear: forensics refuses it
refused = {"whole_module.pt": "pickled nn.Module", "legacy_state_dict.pt": "legacy format"}
(out / "expected.json").write_text(json.dumps({"torch": torch.__version__, "files": expected, "refused": refused},
                                              indent=2))
print(f"wrote {len(expected)} golden checkpoints to {out} (torch {torch.__version__})")
