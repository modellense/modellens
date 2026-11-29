# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Reader for ModelLens' built-in quantized safetensors format (core; the writer is in mll-modify)."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import tensorio

FORMAT = "modellens-quant-v1"


def dequantize_int8(q: np.ndarray, scale: np.ndarray, shape: list[int]) -> np.ndarray:
    return (q.astype(np.float32) * scale[:, None]).reshape(shape)


def dequantize_int4(packed: np.ndarray, scale: np.ndarray, shape: list[int], group: int) -> np.ndarray:
    rows = packed.shape[0]
    u = np.empty((rows, packed.shape[1] * 2), dtype=np.int8)
    u[:, 0::2] = (packed & 0x0F).astype(np.int8)
    u[:, 1::2] = (packed >> 4).astype(np.int8)
    q = (u - 8).astype(np.float32).reshape(rows, -1, group)
    w = (q * scale.astype(np.float32)[:, :, None]).reshape(rows, -1)
    cols = int(np.prod(shape[1:])) if len(shape) > 1 else 1
    return w[:, :cols].reshape(shape)


def dequantize(path: str | Path) -> dict[str, np.ndarray]:
    """Load a built-in quantized safetensors file back to float32 arrays."""
    arrays, _, meta = tensorio.load(path)
    manifest = json.loads(meta.get("modellens.quantization", "{}"))
    if manifest.get("format") != FORMAT:
        raise ValueError(f"{path} is not a {FORMAT} file")
    out = {}
    for name, a in arrays.items():
        if name.endswith(".qscale"):
            continue
        info = manifest["tensors"].get(name)
        if not info:
            out[name] = a.astype(np.float32) if a.dtype != np.float32 else a
        elif manifest["method"] == "int8":
            out[name] = dequantize_int8(a, arrays[name + ".qscale"], info["shape"])
        else:
            out[name] = dequantize_int4(a, arrays[name + ".qscale"], info["shape"],
                                        info.get("group", manifest["group_size"]))
    return out
