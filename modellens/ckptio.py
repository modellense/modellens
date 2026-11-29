# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Read PyTorch checkpoint tensors for weight forensics without unpickling (v0.10.0).

`CheckpointIndex(path)` offers the `TensorIndex` interface forensics uses (names, shape, dtype, numel, raw,
array, row_blocks) over one torch zip checkpoint or a folder of them.

* Where every tensor lives (storage record, offset, strides, dtype) comes from `pickle_safe.read_checkpoint`:
  CPython's unpickler with every import replaced by an inert stand-in, in a child process with CPU, memory and
  time limits. This process never parses a pickle and never imports torch.
* The values are the raw little-endian bytes of the zip's `<archive>/data/<key>` records, memory-mapped
  read-only from one open file descriptor. Only stored (uncompressed) records are read, located through the
  central directory; local headers give only the name and extra-field lengths.
* Everything that cannot be read exactly is refused for the whole file (`CheckpointRefused`, naming the
  file): skipping a tensor could turn a changed model into "identical" (plan-v0.10.0 revisions #3, #15).

In a folder, training-state files (`detectors.files.TRAINING_STATE`, matched on the name as listed) and files
that are not pickles are skipped, with the reason in `skipped`. Tensor names are the state-dict names; only
when two read files share a name are all names prefixed with their file's stem.
"""
from __future__ import annotations

import mmap
import os
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Iterator

import numpy as np

from .detectors.files import PICKLE_EXTS, TRAINING_STATE
from .detectors.pickle_safe import STORAGE_DTYPES, read_checkpoint
from .tensorio import bf16_to_f32

MAX_ENTRIES = 100_000
EXTRA_ELEMENTS = 10 ** 6            # logical elements allowed beyond 4 x stored elements (stride-0 views)
CRC_BLOCK = 64 << 20
# storage dtype (safetensors spelling) -> little-endian numpy dtype of the stored values (BF16 kept as uint16)
NP = {"F32": "<f4", "F64": "<f8", "F16": "<f2", "BF16": "<u2", "I64": "<i8", "I32": "<i4", "I16": "<i2",
      "I8": "i1", "U8": "u1", "BOOL": "?"}
STORAGE_CLASS = {v: k for k, v in STORAGE_DTYPES.items() if k != "UntypedStorage"}
ALLOWED_GLOBALS = {"torch._utils._rebuild_tensor_v2", "torch._utils._rebuild_parameter", "collections.OrderedDict",
                   "torch.Size"} | {f"torch.{k}" for k in STORAGE_DTYPES if k != "UntypedStorage"}


class CheckpointRefused(ValueError):
    """The checkpoint cannot be read exactly; the message names the file and the reason."""


def _refuse(path: Path, why: str):
    raise CheckpointRefused(f"{path.name}: {why}")


def is_checkpoint_path(path: Path) -> bool:
    """A pickle-extension file, or a folder with no .safetensors file and at least one pickle-extension file.
    A file with another name (an HF cache blob) is a checkpoint when it starts like a zip (review W1)."""
    if path.is_dir():
        files = [p for p in path.iterdir() if p.is_file()]
        return not any(p.suffix == ".safetensors" for p in files) and any(p.suffix.lower() in PICKLE_EXTS for p in files)
    if path.suffix.lower() in PICKLE_EXTS:
        return True
    if path.suffix.lower() == ".safetensors":
        return False
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"PK\x03\x04"
    except OSError:
        return False


# ---------------------------------------------------------------- zip directory, read by hand where it matters
def _eocd(fh, size: int) -> tuple[int, int, int]:
    """(entries, central directory size, central directory offset) from the end-of-central-directory record (ZIP64 aware), read
    before `zipfile` parses anything, so a huge directory is refused cheaply."""
    tail = min(size, 65536 + 22)
    fh.seek(size - tail)
    buf = fh.read(tail)
    pos = buf.rfind(b"PK\x05\x06")
    if pos < 0 or pos + 22 > len(buf):
        raise ValueError("no end-of-central-directory record")
    entries, cd_size, cd_off = struct.unpack("<HII", buf[pos + 10:pos + 12] + buf[pos + 12:pos + 20])
    if entries == 0xFFFF or cd_off == 0xFFFFFFFF:
        loc = buf.rfind(b"PK\x06\x07", 0, pos)
        if loc < 0:
            raise ValueError("ZIP64 locator missing")
        z64 = struct.unpack("<Q", buf[loc + 8:loc + 16])[0]
        fh.seek(z64)
        rec = fh.read(56)
        if rec[:4] != b"PK\x06\x06":
            raise ValueError("ZIP64 end record missing")
        entries, cd_size, cd_off = struct.unpack("<QQQ", rec[32:56])
    return entries, cd_size, cd_off


def _descriptor_len(mm, at: int, zip64: bool) -> int:
    """A data descriptor after a record (flag 0x08): optional signature, CRC, two sizes (4 or 8 bytes)."""
    sig = mm[at:at + 4] == b"PK\x07\x08"
    return (4 if sig else 0) + 4 + (16 if zip64 else 8)


class _File:
    """One checkpoint file: refused, or every tensor located and checked."""

    def __init__(self, path: Path):
        self.path = path
        self.tensors: dict[str, tuple] = {}         # name -> (dtype, shape, key, offset, stride)
        self.storages: dict[str, np.ndarray] = {}   # key -> 1-D read-only view of the record
        self._fh = self._mm = None
        fh = open(path, "rb")
        self._fh = fh
        try:
            self._open(fh)
        except (CheckpointRefused, _NotPickle):
            self.close()
            raise
        except (OSError, ValueError, OverflowError, zipfile.BadZipFile, struct.error) as exc:
            self.close()
            _refuse(path, f"unreadable zip ({type(exc).__name__}: {str(exc)[:120]})")

    def close(self) -> None:
        """Drop the views and unmap; a mapping still referenced by a caller's array stays valid until freed."""
        self.storages = {}
        if self._mm is not None:
            try:
                self._mm.close()
            except BufferError:      # numpy views still exported: the mapping is freed with them
                pass
            self._mm = None
        if self._fh is not None:
            self._fh.close()
            self._fh = None

    def _identity(self, fh) -> tuple:
        st = os.fstat(fh.fileno())
        ps = os.stat(self.path)
        return tuple((x.st_dev, x.st_ino, x.st_size, x.st_mtime_ns, x.st_ctime_ns) for x in (st, ps))

    def _open(self, fh) -> None:
        path = self.path
        before = self._identity(fh)
        if before[0] != before[1]:
            _refuse(path, "file changed while it was read")
        size = before[0][2]
        if fh.read(4) != b"PK\x03\x04":
            fh.seek(0)
            if zipfile.is_zipfile(fh):
                _refuse(path, "zip data does not start at offset 0 (prepended data)")
            info = read_checkpoint(path)
            if info.format == "not a pickle":
                raise _NotPickle(info.warnings[0] if info.warnings else "not a pickle")
            _refuse(path, f"{info.format} format: forensics reads only torch zip checkpoints (torch >= 1.6)")
        entries, cd_size, cd_off = _eocd(fh, size)
        # zipfile parses the directory by its byte size, not by the stated count (review W2)
        if entries > MAX_ENTRIES or cd_size // 46 > MAX_ENTRIES:
            _refuse(path, f"{max(entries, cd_size // 46)} zip entries (limit {MAX_ENTRIES})")
        info = read_checkpoint(path)                         # child process: the only place pickles are parsed
        if self._identity(fh) != before:
            _refuse(path, "file changed while it was read")
        no_pkl = "zip archive without .pkl members"          # the reader's own words for it (review W5)
        if not info.is_pickle or (info.rebuilt == 0 and any(w.startswith(no_pkl) for w in info.warnings)):
            raise _NotPickle(no_pkl if info.is_pickle else (info.warnings[0] if info.warnings else "not a pickle"))
        self._check_info(info)
        fh.seek(0)
        z = zipfile.ZipFile(fh)
        if z.start_dir != cd_off:
            _refuse(path, "central directory offset disagrees with the end record (prepended data)")
        infos = z.infolist()
        if len(infos) != entries or entries == 0:
            _refuse(path, f"zip entries: the end record says {entries}, the directory holds {len(infos)}")
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            _refuse(path, "duplicate zip entry names")
        if not infos or min(i.header_offset for i in infos) != 0:
            _refuse(path, "first local header is not at offset 0")
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        self._mm = mm
        spans, data_at = [], {}
        for i in infos:
            ho = i.header_offset
            if ho + 30 > size or mm[ho:ho + 4] != b"PK\x03\x04":
                _refuse(path, f"{i.filename}: local header missing")
            nl, el = struct.unpack("<HH", mm[ho + 26:ho + 30])
            if mm[ho + 30:ho + 30 + nl] != i.filename.encode("utf-8" if i.flag_bits & 0x800 else "cp437"):
                _refuse(path, f"{i.filename}: local header names another record")
            start = ho + 30 + nl + el
            end = start + i.compress_size
            if end > size:
                _refuse(path, f"{i.filename}: record runs past the end of the file")
            if i.flag_bits & 0x08:
                end += _descriptor_len(mm, end, i.file_size > 0xFFFFFFFF or i.compress_size > 0xFFFFFFFF
                                       or ho > 0xFFFFFFFF or b"\x01\x00" in i.extra[:2])
            spans.append((ho, end, i.filename))
            data_at[i.filename] = (start, i)
        spans.sort()
        for (a0, a1, an), (b0, _, bn) in zip(spans, spans[1:]):
            if b0 < a1:
                _refuse(path, f"zip records overlap: {an} and {bn}")
        if spans and spans[-1][1] > cd_off:
            _refuse(path, f"zip records overlap the central directory: {spans[-1][2]}")
        self._map_storages(info, data_at)
        if self._identity(fh) != before:
            _refuse(path, "file changed while it was read")

    def _check_info(self, info) -> None:
        path = self.path
        if info.format != "pytorch zip":
            _refuse(path, f"{info.format} format: forensics reads only torch zip checkpoints (torch >= 1.6)")
        bad = sorted(set(info.unsafe_globals) | (set(info.harmless_globals) - ALLOWED_GLOBALS))
        if bad:
            _refuse(path, f"globals outside the forensics allowlist: {', '.join(bad[:10])}")
        if not info.verified or info.malformed:
            _refuse(path, f"not verified by the checkpoint reader ({'; '.join(info.warnings[:2])})")
        if info.warnings:
            _refuse(path, f"checkpoint reader warnings: {'; '.join(info.warnings[:2])}")
        if info.byteorder not in (None, "little"):
            if info.byteorder == "big":
                _refuse(path, "big-endian checkpoint (out of scope)")
            _refuse(path, f"malformed byteorder record {info.byteorder[:16]!r}")
        unlocated = [n for n, t in info.tensors.items() if t.storage is None]
        if unlocated:
            _refuse(path, f"tensor {unlocated[0]}: storage reference is not a plain torch storage (persistent id)")
        if not (info.rebuilt == info.located == info.reached == info.kept):
            _refuse(path, f"tensors not reachable under a unique name (rebuilt {info.rebuilt}, located "
                          f"{info.located}, reached {info.reached}, named {info.kept})")
        seen: dict[str, tuple] = {}
        for n, t in info.tensors.items():
            if t.dtype not in NP:
                _refuse(path, f"tensor {n}: unsupported storage dtype {t.dtype} "
                              f"(torch.{STORAGE_CLASS.get(t.dtype, t.dtype)})")
            if seen.setdefault(t.storage, (t.dtype, t.snumel)) != (t.dtype, t.snumel):
                _refuse(path, f"storage {t.storage} is used with two different dtypes or sizes")
            if any(s < 0 for s in t.stride):
                _refuse(path, f"tensor {n}: negative stride")
        logical = sum(int(np.prod(t.shape, dtype=object)) for t in info.tensors.values())
        stored = sum(sn for _, sn in seen.values())
        if logical > 4 * stored + EXTRA_ELEMENTS:
            _refuse(path, f"{logical} logical elements over {stored} stored ones (budget)")
        self._info = info

    def _map_storages(self, info, data_at) -> None:
        path = self.path
        for n, t in info.tensors.items():
            rec = f"{info.archive}/data/{t.storage}"
            if rec not in data_at:
                _refuse(path, f"tensor {n}: record {rec} missing")
            start, zi = data_at[rec]
            if t.storage not in self.storages:
                if zi.compress_type != zipfile.ZIP_STORED or zi.flag_bits & 0x1:
                    _refuse(path, f"record {rec} is compressed or encrypted (torch writes stored records)")
                item = np.dtype(NP[t.dtype]).itemsize
                if zi.file_size != t.snumel * item or zi.compress_size != zi.file_size:
                    _refuse(path, f"record {rec} has {zi.file_size} bytes, storage needs {t.snumel * item}")
                crc = 0
                with memoryview(self._mm) as mv:          # slices of a memoryview do not copy (T11)
                    for a in range(start, start + zi.file_size, CRC_BLOCK):
                        crc = zlib.crc32(mv[a:min(a + CRC_BLOCK, start + zi.file_size)], crc)
                if crc != zi.CRC:
                    _refuse(path, f"record {rec}: CRC mismatch")
                self.storages[t.storage] = np.frombuffer(self._mm, dtype=NP[t.dtype], count=t.snumel, offset=start)
            if int(np.prod(t.shape, dtype=object)):
                last = t.offset + sum((d - 1) * s for d, s in zip(t.shape, t.stride))
                if last >= t.snumel:
                    _refuse(path, f"tensor {n}: view reaches outside its storage")
            self.tensors[n] = (t.dtype, tuple(t.shape), t.storage, t.offset, tuple(t.stride))


class _NotPickle(Exception):
    pass


class CheckpointIndex:
    """TensorIndex-compatible, read-only access to the tensors of a checkpoint file or folder."""

    format = "pytorch checkpoint"

    def __init__(self, path: str | Path):
        path = Path(path)
        self.path = path
        self.skipped: list[dict] = []
        self.notes: list[str] = []
        self.metadata: dict[str, str] = {}
        if path.is_dir():
            files = sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in PICKLE_EXTS)
        else:
            files = [path]
            if TRAINING_STATE.match(path.name):
                self.notes.append(f"{path.name}: training state by its name; read because it was named explicitly")
        opened: list[_File] = []
        for f in files:
            if path.is_dir() and TRAINING_STATE.match(f.name):
                self.skipped.append({"file": f.name, "reason": "training state (skipped as scan does)"})
                continue
            try:
                opened.append(_File(f))
            except _NotPickle as exc:
                if not path.is_dir():
                    self._close_all(opened)
                    _refuse(f, f"not a pickle: {exc}")
                self.skipped.append({"file": f.name, "reason": f"not a pickle ({exc})"})
            except BaseException:
                self._close_all(opened)
                raise
        self._files = opened
        if not any(o.tensors for o in opened):
            self.close()
            _refuse(path, "no tensors to read" + (f" (skipped: {', '.join(s['file'] for s in self.skipped)})"
                                                  if self.skipped else ""))
        all_names = [n for o in opened for n in o.tensors]
        prefix = len(set(all_names)) != len(all_names)
        self._t: dict[str, tuple] = {}
        for o in opened:
            for n, t in o.tensors.items():
                full = f"{o.path.stem}.{n}" if prefix else n
                if full in self._t:
                    self.close()
                    _refuse(path, f"tensor name {full} occurs in two files even with file prefixes")
                self._t[full] = (o, *t)

    @staticmethod
    def _close_all(files) -> None:
        for o in files:
            o.close()

    def close(self) -> None:
        """Release file descriptors and mappings (review W9). Arrays already returned stay valid."""
        self._close_all(getattr(self, "_files", []))

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- TensorIndex interface
    def names(self) -> list[str]:
        return sorted(self._t)

    def __contains__(self, name: str) -> bool:
        return name in self._t

    def shape(self, name: str) -> list[int]:
        return list(self._t[name][2])

    def dtype(self, name: str) -> str:
        return self._t[name][1]

    def numel(self, name: str) -> int:
        n = 1
        for d in self.shape(name):
            n *= d
        return n

    def total_params(self) -> int:
        return sum(self.numel(n) for n in self.names())

    def raw(self, name: str) -> np.ndarray:
        """Stored values without decoding (read-only view; BF16 as uint16)."""
        f, dt, shape, key, offset, stride = self._t[name]
        st = f.storages[key]
        if not int(np.prod(shape, dtype=object)):
            return np.empty(shape, dtype=st.dtype)
        item = st.dtype.itemsize
        return np.lib.stride_tricks.as_strided(st[offset:], shape=shape, strides=[s * item for s in stride],
                                               writeable=False)

    def array(self, name: str, rows: slice | None = None) -> np.ndarray:
        r = self.raw(name)
        block = r if rows is None or r.ndim == 0 else r[rows]
        dt = self.dtype(name)
        if dt == "BF16":
            return bf16_to_f32(np.asarray(block))
        out = np.asarray(block)
        if out.dtype == np.float64:
            return out.astype(np.float64)
        return out.astype(np.float32) if out.dtype.kind == "f" else out.astype(out.dtype.newbyteorder("="))

    def row_blocks(self, name: str, block_bytes: int = 64 << 20) -> Iterator[slice]:
        shape = self.shape(name)
        if len(shape) == 0:
            yield slice(None)
            return
        row = max(1, self.numel(name) // max(1, shape[0])) * 4
        step = max(1, block_bytes // row)
        for i in range(0, shape[0], step):
            yield slice(i, min(shape[0], i + step))

