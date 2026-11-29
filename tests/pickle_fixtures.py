# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Raw pickle-opcode writer that mirrors what torch.save emits (protocol 2).

Independent of modellens' reader: bytes are written opcode by opcode, so tests check the
reader against the format, not against itself.
"""
from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

STORAGE_BYTES = {"FloatStorage": 4, "HalfStorage": 2, "BFloat16Storage": 2, "DoubleStorage": 8,
                 "LongStorage": 8, "IntStorage": 4, "ByteStorage": 1, "BoolStorage": 1}


class Ops:
    def __init__(self, proto=2):
        self.b = bytearray(b"\x80" + bytes([proto]))
        self.memo = 0

    def raw(self, data: bytes):
        self.b += data
        return self

    def put(self):  # BINPUT like torch's pickler
        self.b += b"q" + bytes([self.memo % 256])
        self.memo += 1
        return self

    def glob(self, module, name):
        self.b += b"c" + module.encode() + b"\n" + name.encode() + b"\n"
        return self.put()

    def inst(self, module, name):
        self.b += b"i" + module.encode() + b"\n" + name.encode() + b"\n"
        return self

    def s(self, text):
        data = text.encode()
        self.b += b"X" + struct.pack("<I", len(data)) + data
        return self.put()

    def i(self, n):
        if 0 <= n < 256:
            self.b += b"K" + bytes([n])
        elif 0 <= n < 65536:
            self.b += b"M" + struct.pack("<H", n)
        elif -2 ** 31 <= n < 2 ** 31:
            self.b += b"J" + struct.pack("<i", n)
        else:                                            # LONG1, as pickle protocol 2 writes big ints
            raw = n.to_bytes((n.bit_length() + 8) // 8, "little", signed=True)
            self.b += b"\x8a" + bytes([len(raw)]) + raw
        return self

    def tup(self, items):
        """items: list of callables that emit one value each."""
        n = len(items)
        if n == 0:
            self.b += b")"
            return self
        if n <= 3:
            for f in items:
                f()
            self.b += {1: b"\x85", 2: b"\x86", 3: b"\x87"}[n]
        else:
            self.b += b"("
            for f in items:
                f()
            self.b += b"t"
        return self.put()

    def mark(self):
        self.b += b"("
        return self

    def stop(self):
        self.b += b"."
        return bytes(self.b)


def tensor(o: Ops, storage: str, key: str, shape: tuple, legacy=False, seven_args=False):
    numel = 1
    for d in shape:
        numel *= d
    stride = []
    acc = 1
    for d in reversed(shape):
        stride.insert(0, acc)
        acc *= d
    o.glob("torch._utils", "_rebuild_tensor_v2")
    o.mark()
    # persistent id: ('storage', cls, key, location, numel[, view_metadata])
    o.mark().s("storage").glob("torch", storage).s(key).s("cpu").i(numel)
    if legacy:
        o.raw(b"N")
    o.raw(b"t").put().raw(b"Q").put()          # TUPLE, BINPERSID
    o.i(0)                                       # storage_offset
    o.tup([(lambda d=d: o.i(d)) for d in shape])
    o.tup([(lambda s=s: o.i(s)) for s in stride])
    o.raw(b"\x89")                               # requires_grad False
    o.glob("collections", "OrderedDict").raw(b")R").put()  # backward_hooks
    if seven_args:
        o.raw(b"}")                              # metadata dict
    o.raw(b"t").put().raw(b"R").put()            # args tuple, REDUCE
    return numel * STORAGE_BYTES.get(storage, 4)


def state_dict_pickle(tensors: dict, legacy=False, nested_under: str | None = None, seven=False) -> tuple[bytes, dict]:
    """tensors: name -> (storage class, shape). Returns (pickle bytes, key -> nbytes)."""
    o = Ops()
    sizes = {}
    if nested_under:
        o.raw(b"}").put().s(nested_under)
    o.glob("collections", "OrderedDict").raw(b")R").put()
    o.mark()
    for k, (name, (storage, shape)) in enumerate(tensors.items()):
        o.s(name)
        sizes[str(k)] = tensor(o, storage, str(k), shape, legacy=legacy, seven_args=seven)
    o.raw(b"u")                                  # SETITEMS
    if nested_under:
        o.raw(b"s")                              # SETITEM into outer dict
    return o.stop(), sizes


def write_zip_ckpt(path: Path, tensors: dict, nested_under=None, seven=False, archive="archive") -> Path:
    data, sizes = state_dict_pickle(tensors, nested_under=nested_under, seven=seven)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{archive}/data.pkl", data)
        z.writestr(f"{archive}/version", "3\n")
        for key, n in sizes.items():
            z.writestr(f"{archive}/data/{key}", b"\0" * n)
    return path


def _pickle_value(o: Ops, v) -> None:
    if isinstance(v, int):
        o.raw(b"\x8a" + bytes([(v.bit_length() + 8) // 8]) + v.to_bytes((v.bit_length() + 8) // 8, "little", signed=True))
    elif isinstance(v, dict):
        o.raw(b"}").put().mark()
        for k, x in v.items():
            o.s(k)
            _pickle_value(o, x)
        o.raw(b"u")


def write_legacy_ckpt(path: Path, tensors: dict) -> Path:
    MAGIC = 0x1950A86A20F9469CFC6C
    parts = []
    o = Ops()
    _pickle_value(o, MAGIC)
    parts.append(o.stop())
    o = Ops()
    _pickle_value(o, 1001)
    parts.append(o.stop())
    o = Ops()
    o.raw(b"}").put().mark().s("protocol_version").i(1001).s("little_endian").raw(b"\x88").raw(b"u")
    parts.append(o.stop())
    data, sizes = state_dict_pickle(tensors, legacy=True)
    parts.append(data)
    o = Ops()
    o.raw(b"]").put().mark()
    for k in sizes:
        o.s(k)
    o.raw(b"e")
    parts.append(o.stop())
    blob = b"".join(parts) + b"".join(b"\0" * (8 + n) for n in sizes.values())
    path.write_bytes(blob)
    return path


def malicious_pickle(kind: str, sentinel: Path) -> bytes:
    """Pickles that would run code if loaded with pickle.load."""
    cmd = f"touch {sentinel}"
    o = Ops()
    if kind == "os_system":
        o.glob("os", "system").mark().s(cmd).raw(b"tR")
    elif kind == "exec":
        o.glob("builtins", "exec").mark().s(f"open({str(sentinel)!r}, 'w')").raw(b"tR")
    elif kind == "inst":
        o.mark().s(cmd).inst("os", "system")
    elif kind == "obj":
        o.mark().glob("subprocess", "Popen").mark().s("touch").s(str(sentinel)).raw(b"l").raw(b"o")
    elif kind == "newobj":
        o.glob("subprocess", "Popen").mark().mark().s("touch").s(str(sentinel)).raw(b"l").raw(b"t\x81")
    elif kind == "build":
        o.glob("collections", "OrderedDict").raw(b")R").raw(b"}").s("__setstate__").glob("os", "system").raw(b"sb")
    elif kind == "stack_global":
        b = bytearray(b"\x80\x04")
        for t in ("posix", "system"):
            d = t.encode()
            b += b"\x8c" + bytes([len(d)]) + d
        b += b"\x93"
        d = cmd.encode()
        b += b"\x8c" + bytes([len(d)]) + d + b"\x85R."
        return bytes(b)
    elif kind == "ext":
        o.raw(b"\x82\x07").mark().s(cmd).raw(b"tR")
    else:
        raise ValueError(kind)
    return o.stop()


def zip_with_pickle(path: Path, data: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("archive/data.pkl", data)
    return path


def blob_buffer(*parts: bytes) -> io.BytesIO:
    return io.BytesIO(b"".join(parts))


# ---------------------------------------------------------------- v0.10.0: checkpoints with real data
NP_STORAGE = {"float32": "FloatStorage", "float64": "DoubleStorage", "float16": "HalfStorage", "int64": "LongStorage",
              "int32": "IntStorage", "int16": "ShortStorage", "int8": "CharStorage", "uint8": "ByteStorage",
              "bool": "BoolStorage"}


class View:
    """A tensor entry: a view of storage `key` (offset and strides in elements, as torch stores them)."""

    def __init__(self, key, shape, offset=0, stride=None, parameter=False):
        self.key, self.shape, self.offset, self.parameter = key, tuple(shape), offset, parameter
        if stride is None:
            stride, acc = [], 1
            for d in reversed(shape):
                stride.insert(0, acc)
                acc *= d
        self.stride = tuple(stride)


def _view_pickle(o: Ops, storage_cls: str, v: View, snumel: int, pid=None):
    if v.parameter:
        o.glob("torch._utils", "_rebuild_parameter")
        o.mark()
    o.glob("torch._utils", "_rebuild_tensor_v2")
    o.mark()
    if pid is None:
        o.mark().s("storage").glob("torch", storage_cls).s(v.key).s("cpu").i(snumel)
        o.raw(b"t").put().raw(b"Q").put()
    else:
        pid(o)
    o.i(v.offset)
    o.tup([(lambda d=d: o.i(d)) for d in v.shape])
    o.tup([(lambda s=s: o.i(s)) for s in v.stride])
    o.raw(b"\x89")
    o.glob("collections", "OrderedDict").raw(b")R").put()
    o.raw(b"t").put().raw(b"R").put()
    if v.parameter:
        o.raw(b"\x89")                                   # requires_grad
        o.glob("collections", "OrderedDict").raw(b")R").put()
        o.raw(b"t").put().raw(b"R").put()


class _Unseekable:
    """A write-only stream without seek/tell: zipfile then writes data descriptors (flag 0x08) and zeros in
    the local headers, which is the layout torch 2.x's writer produces."""

    def __init__(self, f):
        self.f = f

    def write(self, b):
        return self.f.write(b)

    def flush(self):
        self.f.flush()


def write_data_ckpt(path: Path, storages: dict, entries: dict, layout="plain", archive="archive",
                    extra_records: dict | None = None, pid_override: dict | None = None,
                    prefix_pickle=None, memo_tied: dict | None = None) -> Path:
    """storages: key -> numpy array (1-D, its dtype picks the storage class); entries: name -> View.
    layout: 'plain' (zipfile.writestr), 'torch' (data descriptors via an unseekable stream), 'zip64'
    (force_zip64 records). memo_tied: name -> other name, pickled as a memo GET of the other tensor (tied).
    Writes real little-endian bytes. Independent of modellens' reader."""
    import numpy as np
    o = Ops()
    if prefix_pickle:
        prefix_pickle(o)
    o.glob("collections", "OrderedDict").raw(b")R").put()
    o.mark()
    memo_of = {}
    for name, v in entries.items():
        o.s(name)
        if memo_tied and name in memo_tied:
            o.raw(b"h" + bytes([memo_of[memo_tied[name]]]))      # BINGET: the same object
            continue
        arr = storages[v.key]
        pid = (pid_override or {}).get(name)
        _view_pickle(o, NP_STORAGE[arr.dtype.name] if arr.dtype.name in NP_STORAGE else arr.dtype.name, v,
                     arr.size, pid)
        memo_of[name] = (o.memo - 1) % 256
    o.raw(b"u")
    data = o.stop()
    records = {f"{archive}/data.pkl": data, f"{archive}/version": b"3\n"}
    for key, arr in storages.items():
        records[f"{archive}/data/{key}"] = np.ascontiguousarray(arr).astype(arr.dtype.newbyteorder("<")).tobytes()
    records.update(extra_records or {})
    if layout == "torch":
        with open(path, "wb") as raw, zipfile.ZipFile(_Unseekable(raw), "w") as z:
            for n, b in records.items():
                with z.open(n, "w") as f:
                    f.write(b)
    else:
        with zipfile.ZipFile(path, "w") as z:
            for n, b in records.items():
                if layout == "zip64":
                    with z.open(n, "w", force_zip64=True) as f:
                        f.write(b)
                else:
                    z.writestr(n, b)
    return path


def state_dict_ckpt(path: Path, arrays: dict, layout="plain", parameter=False) -> Path:
    """name -> numpy array, one storage per tensor (BF16: pass (uint16 array, 'BFloat16Storage'))."""
    storages, entries = {}, {}
    for k, (name, arr) in enumerate(arrays.items()):
        storages[str(k)] = arr.reshape(-1)
        entries[name] = View(str(k), arr.shape, parameter=parameter)
    return write_data_ckpt(path, storages, entries, layout=layout)
