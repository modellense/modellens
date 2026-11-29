# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Minimal safetensors read/write on numpy (no torch needed).

BF16 has no numpy dtype: it is read by widening to float32 and written by
rounding float32 to the top 16 bits (round-to-nearest-even).
"""
from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Iterator

import numpy as np

DTYPES = {"F64": np.float64, "F32": np.float32, "F16": np.float16, "I64": np.int64, "I32": np.int32,
          "I16": np.int16, "I8": np.int8, "U8": np.uint8, "BOOL": np.bool_}
NP_TO_ST = {np.dtype(v): k for k, v in DTYPES.items()}


def read_header(path: str | Path) -> tuple[dict, int]:
    """Return (header, data_start)."""
    with open(path, "rb") as f:
        n = struct.unpack("<Q", f.read(8))[0]
        if n > 200_000_000:
            raise ValueError(f"implausible safetensors header in {path}")
        return json.loads(f.read(n)), 8 + n


def bf16_to_f32(raw: np.ndarray) -> np.ndarray:
    return (raw.astype(np.uint32) << 16).view(np.float32)


def f32_to_bf16(x: np.ndarray) -> np.ndarray:
    u = np.ascontiguousarray(x, dtype=np.float32).view(np.uint32)
    rounded = u + 0x7FFF + ((u >> 16) & 1)
    return (rounded >> 16).astype(np.uint16)


def _decode(buf: bytes, dtype: str, shape: list[int]) -> np.ndarray:
    if dtype == "BF16":
        return bf16_to_f32(np.frombuffer(buf, dtype=np.uint16)).reshape(shape)
    if dtype not in DTYPES:
        raise ValueError(f"unsupported safetensors dtype {dtype}")
    return np.frombuffer(buf, dtype=DTYPES[dtype]).reshape(shape).copy()


def iter_tensors(path: str | Path) -> Iterator[tuple[str, np.ndarray, str]]:
    """Yield (name, array, original_dtype) one tensor at a time (low memory)."""
    header, start = read_header(path)
    header.pop("__metadata__", None)
    with open(path, "rb") as f:
        for name, t in sorted(header.items(), key=lambda kv: kv[1]["data_offsets"][0]):
            a, b = t["data_offsets"]
            f.seek(start + a)
            yield name, _decode(f.read(b - a), t["dtype"], t["shape"]), t["dtype"]


def load(path: str | Path) -> tuple[dict[str, np.ndarray], dict[str, str], dict]:
    header, _ = read_header(path)
    meta = header.get("__metadata__") or {}
    arrays, dtypes = {}, {}
    for name, arr, dt in iter_tensors(path):
        arrays[name], dtypes[name] = arr, dt
    return arrays, dtypes, meta


def save(path: str | Path, tensors: dict[str, np.ndarray], dtypes: dict[str, str] | None = None,
         metadata: dict[str, str] | None = None) -> Path:
    """Write tensors. `dtypes[name]` may force a storage dtype (e.g. 'BF16')."""
    dtypes = dtypes or {}
    header: dict = {}
    blobs: list[bytes] = []
    offset = 0
    for name in tensors:
        arr = tensors[name]
        want = dtypes.get(name)
        if want == "BF16":
            data = f32_to_bf16(arr.astype(np.float32)).tobytes()
            st = "BF16"
        else:
            if want:
                arr = arr.astype(DTYPES[want])
            arr = np.ascontiguousarray(arr)
            st = NP_TO_ST[arr.dtype]
            data = arr.tobytes()
        header[name] = {"dtype": st, "shape": list(arr.shape), "data_offsets": [offset, offset + len(data)]}
        blobs.append(data)
        offset += len(data)
    if metadata:
        header["__metadata__"] = {str(k): str(v) for k, v in metadata.items()}
    raw = json.dumps(header, separators=(",", ":")).encode()
    raw += b" " * (-len(raw) % 8)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(struct.pack("<Q", len(raw)))
        f.write(raw)
        for b in blobs:
            f.write(b)
    return path


class TensorIndex:
    """Random, memory-mapped access to tensors by name across one file or a sharded folder.

    `raw(name)` returns a zero-copy memmap view of the stored values (BF16 as uint16);
    `array(name, rows)` decodes a row block to float32 (or the stored dtype for ints).
    Files written by ModelLens' built-in int8/int4 quantizer are exposed dequantized,
    with their `.qscale` tensors hidden and dtype reported as e.g. "INT8(modellens)".
    """

    def __init__(self, path: str | Path):
        path = Path(path)
        self.path = path
        files = sorted(path.glob("*.safetensors")) if path.is_dir() else [path]
        if not files:
            raise ValueError(f"no .safetensors files in {path}")
        self._loc: dict[str, tuple[Path, int, str, list[int]]] = {}
        self._maps: dict[Path, np.memmap] = {}
        self._dequant: dict[str, np.ndarray] = {}
        self._qdtype: dict[str, str] = {}
        self.metadata: dict[str, str] = {}
        for f in files:
            header, start = read_header(f)
            meta = header.pop("__metadata__", None) or {}
            self.metadata.update(meta)
            if "modellens.quantization" in meta:
                self._load_quantized(f, meta)
                continue
            size = f.stat().st_size - start
            self._maps[f] = np.memmap(f, dtype=np.uint8, mode="r", offset=start, shape=(size,)) if size else None
            for name, t in header.items():
                if name in self._loc:
                    raise ValueError(f"duplicate tensor {name!r} in {self._loc[name][0].name} and {f.name}")
                self._loc[name] = (f, t["data_offsets"][0], t["dtype"], t["shape"])

    def _load_quantized(self, f: Path, meta: dict) -> None:
        from .quantformat import dequantize  # local import: avoids a cycle
        manifest = json.loads(meta["modellens.quantization"])
        for name, arr in dequantize(f).items():
            self._dequant[name] = arr
            if name in manifest.get("tensors", {}):
                self._qdtype[name] = f"{str(manifest.get('method', 'q')).upper()}(modellens)"

    def names(self) -> list[str]:
        return sorted(set(self._loc) | set(self._dequant))

    def __contains__(self, name: str) -> bool:
        return name in self._loc or name in self._dequant

    def shape(self, name: str) -> list[int]:
        if name in self._dequant:
            return list(self._dequant[name].shape)
        return list(self._loc[name][3])

    def dtype(self, name: str) -> str:
        if name in self._dequant:
            return self._qdtype.get(name, "F32")
        return self._loc[name][2]

    def numel(self, name: str) -> int:
        n = 1
        for d in self.shape(name):
            n *= d
        return n

    def total_params(self) -> int:
        return sum(self.numel(n) for n in self.names())

    def raw(self, name: str) -> np.ndarray:
        """Stored values without decoding (memmap view; BF16 as uint16)."""
        if name in self._dequant:
            return self._dequant[name]
        f, off, dt, shape = self._loc[name]
        np_dt = np.uint16 if dt == "BF16" else DTYPES[dt]
        n = 1
        for d in shape:
            n *= d
        view = self._maps[f][off:off + n * np.dtype(np_dt).itemsize].view(np_dt)
        return view.reshape(shape)

    def array(self, name: str, rows: slice | None = None) -> np.ndarray:
        """Decoded values (float32 for float dtypes, float64 for F64), optionally a block of rows."""
        r = self.raw(name)
        block = r if rows is None or r.ndim == 0 else r[rows]
        if name in self._dequant:
            return np.asarray(block, dtype=np.float32)
        dt = self._loc[name][2]
        if dt == "BF16":
            return bf16_to_f32(np.asarray(block))
        out = np.asarray(block)
        if out.dtype == np.float64:
            return out.copy()  # keep true float64 precision
        return out.astype(np.float32) if out.dtype.kind == "f" else out.copy()

    def row_blocks(self, name: str, block_bytes: int = 64 << 20) -> Iterator[slice]:
        shape = self.shape(name)
        if len(shape) == 0:
            yield slice(None)
            return
        row = max(1, self.numel(name) // max(1, shape[0])) * 4  # decoded f32 bytes per row
        step = max(1, block_bytes // row)
        for i in range(0, shape[0], step):
            yield slice(i, min(shape[0], i + step))
