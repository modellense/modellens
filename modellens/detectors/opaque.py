# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.58.0 (plan with review revisions 1-16): model files mll cannot read, listed as
file profiles (an inventory). The first HEAD_BYTES are looked at (format magic, entropy class) and the whole file is
hashed in CHUNK reads; nothing is decrypted, executed or analysed. A `model_meta.json` beside the file may name it
(a claim, 0.5).

v0.64.0 (plan): for a file whose bytes match the bounded "v3" container shape
(`detectors/container.read_v3`), `file.container` lists the section names, sizes and an entropy/text class per section
(an inventory, still read-only: section bodies are only sampled to classify entropy, ≤ container.MAX_BYTES total via
`os.pread`; nothing decrypted). A v3 file whose sections are all text is labelled "packed script (not weights)"."""
from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import re
from collections import Counter, deque
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ..schemas import Evidence

HEAD_BYTES = 64 * 1024
CHUNK = 1024 * 1024
HASH_MAX = 8 * 1024 ** 3
ENTROPY_MIN_BYTES = 16 * 1024          # review 2: below this the estimate is too noisy to call
ENTROPY_HIGH = 7.95                    # bits per byte, Miller-Madow corrected
MANIFEST = "model_meta.json"
MANIFEST_MAX = 1024 * 1024
MANIFEST_NEST = 64
NAME_KEYS = ("model_name", "name")     # review 15: model_name before name
NAME_MAX = 120
HIGH_LABEL = "unreadable: high entropy (encrypted or compressed)"
TOKENIZER_NAMES = {"tokenizer.model", "spiece.model", "sentencepiece.bpe.model"}
TOKENIZER_SIBLINGS = ("config.json", "tokenizer_config.json")
SOURCE_HEADER, SOURCE_HASH, SOURCE_MANIFEST = "opaque:header", "opaque:hash", "opaque:manifest"
SOURCE_CONTAINER = "opaque:container"          # v0.64.0: the bounded container listing
FIELDS = ("file.size_bytes", "file.sha256", "file.entropy", "file.opaque", "file.container")
FORMATS_FILE = Path(__file__).resolve().parent.parent / "opaque_formats.yaml"
_ID = re.compile(r"^[a-z0-9-]{1,40}$")
_HEX = re.compile(r"^(?:[0-9a-f]{2}){1,16}$")


class OpaqueError(Exception):
    """One unit could not be read; the scan records it and goes on."""


class FormatsFileError(Exception):
    pass


def E(field: str, value: Any, conf: float, source: str, note: str | None = None) -> Evidence:
    return Evidence(field=field, value=value, confidence=conf, source=source, note=note)


# ---------------------------------------------------------------- the format table

def validate(doc) -> list[dict]:
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("formats"), list):
        raise FormatsFileError("opaque_formats.yaml: needs version: 1 and a formats list")
    out, seen = [], set()
    for i, row in enumerate(doc["formats"]):
        where = f"opaque_formats.yaml formats[{i}]"
        if not isinstance(row, dict):
            raise FormatsFileError(f"{where}: not a mapping")
        allowed = {"id", "label", "label_versioned", "extensions", "magic", "version_byte", "verified", "unverified",
                   "source"}
        if extra := set(row) - allowed:
            raise FormatsFileError(f"{where}: unknown keys {sorted(extra)}")
        fid = row.get("id")
        if not isinstance(fid, str) or not _ID.match(fid) or fid in seen:
            raise FormatsFileError(f"{where}: bad or duplicate id")
        seen.add(fid)
        if not isinstance(row.get("label"), str) or not row["label"].strip():
            raise FormatsFileError(f"{where}: label")
        exts = row.get("extensions")
        if not isinstance(exts, list) or not exts or not all(isinstance(e, str) and re.match(r"^\.[a-z0-9]{1,12}$", e)
                                                               for e in exts):
            raise FormatsFileError(f"{where}: extensions (lower case, with the dot)")
        magic = row.get("magic")
        if magic is not None and (not isinstance(magic, str) or not _HEX.match(magic)):
            raise FormatsFileError(f"{where}: magic (hex bytes)")
        vb = row.get("version_byte")
        if vb is not None and (magic is None or not isinstance(vb, int) or isinstance(vb, bool) or not 0 <= vb < 64):
            raise FormatsFileError(f"{where}: version_byte needs a magic and an offset 0-63")
        if vb is not None and "{v}" not in row["label"]:
            raise FormatsFileError(f"{where}: a versioned label needs {{v}}")
        lv = row.get("label_versioned", {})
        if not isinstance(lv, dict) or (lv and vb is None) or not all(
                isinstance(k, int) and isinstance(v, str) for k, v in lv.items()):
            raise FormatsFileError(f"{where}: label_versioned")
        if ("verified" in row) == bool(row.get("unverified")):
            raise FormatsFileError(f"{where}: exactly one of verified or unverified: true")
        if row.get("unverified") and not isinstance(row.get("source"), str):
            raise FormatsFileError(f"{where}: an unverified row needs a source")
        out.append({"id": fid, "label": row["label"], "label_versioned": dict(lv), "extensions": tuple(exts),
                    "magic": bytes.fromhex(magic) if magic else None, "version_byte": vb})
    return out


@lru_cache(maxsize=1)
def formats() -> tuple:
    with open(FORMATS_FILE, encoding="utf-8") as f:
        return tuple(validate(yaml.safe_load(f)))


def extensions() -> frozenset:
    return frozenset(e for row in formats() for e in row["extensions"])


def is_candidate(path: Path) -> bool:
    return path.suffix.lower() in extensions()


def label_for(path: Path, head: bytes) -> tuple[str | None, str | None]:
    """(label, format id) from the magic rows first (any extension of the row), then the extension-only rows."""
    suffix = path.suffix.lower()
    rows = [r for r in formats() if suffix in r["extensions"]]
    for r in rows:
        if r["magic"] and head.startswith(r["magic"]):
            vb = r["version_byte"]
            if vb is None:
                return r["label"], r["id"]
            if len(head) <= vb:
                return None, None
            v = head[vb]
            return r["label_versioned"].get(v, r["label"].replace("{v}", str(v))), r["id"]
    for r in rows:
        if not r["magic"]:
            return r["label"], r["id"]
    return None, None


# ---------------------------------------------------------------- tokenizer guard (O2, review 8)

def _varint(b: bytes, i: int) -> tuple[int, int]:
    n = shift = 0
    while i < len(b) and shift < 64:
        c = b[i]
        n |= (c & 0x7F) << shift
        i += 1
        if not c & 0x80:
            return n, i
        shift += 7
    return -1, i


def looks_sentencepiece(head: bytes, size: int) -> bool:
    """field 1 (LEN) holding {field 1 (LEN) UTF-8 piece, field 2 (fixed32) score}: the first piece of a ModelProto."""
    if len(head) < 8 or head[0] != 0x0A:
        return False
    outer, i = _varint(head, 1)
    if outer <= 0 or outer > size or i + min(outer, len(head) - i) > len(head):
        return False
    inner = head[i:i + outer]
    if len(inner) < 7 or inner[0] != 0x0A:
        return False
    plen, j = _varint(inner, 1)
    if plen <= 0 or j + plen + 5 > len(inner):
        return False
    try:
        inner[j:j + plen].decode("utf-8")
    except UnicodeDecodeError:
        return False
    return inner[j + plen] == 0x15


def is_tokenizer_file(path: Path) -> bool:
    name = path.name.lower()
    if name in TOKENIZER_NAMES or name.endswith(".spm"):
        return True
    if path.suffix.lower() != ".model":
        return False
    if any((path.parent / s).exists() for s in TOKENIZER_SIBLINGS):
        return True
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        st = os.fstat(fd)
        if not os.path.stat.S_ISREG(st.st_mode):
            return False
        return looks_sentencepiece(os.read(fd, 4096), st.st_size)
    except OSError:
        return False
    finally:
        os.close(fd)


# ---------------------------------------------------------------- entropy (O3, review 2)

def entropy_class(head: bytes) -> str:
    """'high' | 'not high' | 'unknown' (fewer than ENTROPY_MIN_BYTES): Shannon bits/byte with the Miller-Madow
    correction ((k - 1) / (2 N ln 2)), on the head only. A statistic, never proof of encryption."""
    n = len(head)
    if n < ENTROPY_MIN_BYTES:
        return "unknown"
    counts = Counter(head)
    h = -sum(c / n * math.log2(c / n) for c in counts.values())
    h += (len(counts) - 1) / (2 * n * math.log(2))
    return "high" if h >= ENTROPY_HIGH else "not high"


# ---------------------------------------------------------------- manifest (O4, review 15)

def _clean(text: str) -> str:
    from .. import secrets
    from .endpoint import escape_control
    return escape_control(secrets.scrub(text))[:NAME_MAX]


def _objects(value, budget: list):
    stack = deque([value])    # 2: popleft, linear on a flat array
    while stack and budget[0] > 0:
        v = stack.popleft()
        budget[0] -= 1
        if isinstance(v, dict):
            yield v
            stack.extend(v.values())
        elif isinstance(v, list):
            stack.extend(v)


@lru_cache(maxsize=256)
def _manifest(folder: str, ident: tuple) -> Any:
    from .endpoint import nest_ok
    try:
        fd = os.open(os.path.join(folder, MANIFEST), os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not os.path.stat.S_ISREG(st.st_mode) or st.st_size > MANIFEST_MAX:
            return None
        data = os.read(fd, MANIFEST_MAX + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > MANIFEST_MAX:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not nest_ok(text, MANIFEST_NEST):
        return None

    def no_constant(c):
        raise ValueError(c)
    try:
        doc = json.loads(text, parse_constant=no_constant)
    except (ValueError, RecursionError):
        return None
    return doc if isinstance(doc, (dict, list)) else None


def manifest_name(path: Path) -> str | None:
    folder = str(path.parent)
    try:
        st = os.stat(os.path.join(folder, MANIFEST))
        ident = (st.st_ino, st.st_size, st.st_mtime_ns)
    except OSError:
        return None
    doc = _manifest(folder, ident)
    if doc is None:
        return None
    wanted = {path.name, path.stem}
    for obj in _objects(doc, [100_000]):
        if not any(isinstance(v, str) and v in wanted for v in obj.values()):
            continue
        for k in NAME_KEYS:
            v = obj.get(k)
            if isinstance(v, str) and v.strip() and v not in wanted:
                cleaned = _clean(v.strip())
                if cleaned:
                    return cleaned
    return None


# ---------------------------------------------------------------- one unit

def _container(fd: int, size: int):
    """v0.64.0: the bounded v3 container listing, via os.pread on the open fd (never past `size`)."""
    from . import container as _c

    def pread(off: int, n: int) -> bytes:
        if off < 0 or n <= 0 or off >= size:
            return b""
        try:
            return os.pread(fd, min(n, size - off), off)
        except OSError:
            return b""
    return _c.read_v3(pread, size)


def _chunks(fd: int, size: int):
    left = size
    while left > 0:
        c = os.read(fd, min(CHUNK, left))
        if not c:
            return
        left -= len(c)
        yield c


def read_unit(path: str | Path, progress=None) -> list[Evidence]:
    path = Path(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError as exc:
        raise OpaqueError(f"cannot open ({errno.errorcode.get(exc.errno, exc.errno)})") from None
    try:
        st = os.fstat(fd)
        if not os.path.stat.S_ISREG(st.st_mode):
            raise OpaqueError("not a regular file")
        size = st.st_size
        ev: list[Evidence] = []
        head = b""
        container = None
        if size > HASH_MAX:
            head = os.read(fd, HEAD_BYTES)
            ev.append(E("file.size_bytes", size, 0.95, SOURCE_HASH, note="too large to hash"))
        else:
            if size > 256 * 1024 * 1024 and progress:
                progress(f"hashing {path.name} ({size // (1024 * 1024)} MiB)")
            h, read = hashlib.sha256(), 0
            for c in _chunks(fd, size):
                if len(head) < HEAD_BYTES:
                    head += c[:HEAD_BYTES - len(head)]
                h.update(c)
                read += len(c)
            after = os.fstat(fd)
            extra = os.read(fd, 1)
            if read != size or extra or (after.st_size, after.st_mtime_ns, after.st_ino) != (
                    st.st_size, st.st_mtime_ns, st.st_ino):
                raise OpaqueError("changed while reading")
            ev += [E("file.size_bytes", size, 0.95, SOURCE_HASH), E("file.sha256", h.hexdigest(), 0.95, SOURCE_HASH)]
        container = _container(fd, size)       # v0.64.0: bounded, read-only, while the fd is open
    except OSError as exc:
        raise OpaqueError(f"cannot read ({errno.errorcode.get(exc.errno, exc.errno)})") from None
    finally:
        os.close(fd)
    label, fid = label_for(path, head)
    klass = entropy_class(head)
    magic_row = fid is not None and any(r["id"] == fid and r["magic"] for r in formats())
    if not magic_row and klass == "high":
        label = HIGH_LABEL
    if container and container["sections"] and all(s["class"] == "text" for s in container["sections"]):
        from .container import SCRIPT_LABEL      # v0.64.0: an all-text v3 file is a packed script, not weights
        label = SCRIPT_LABEL
    ev += [E("architecture.format", label or "unrecognised file", 0.9, SOURCE_HEADER),
           E("file.entropy", klass, 0.9, SOURCE_HEADER, note=f"measured on the first {HEAD_BYTES // 1024} KiB"),
           E("file.opaque", True, 0.95, SOURCE_HEADER)]
    if container:
        ev.append(E("file.container", container, 0.9, SOURCE_CONTAINER,
                    note=f"{len(container['sections'])} section(s), read-only; bodies not decoded"))
    if name := manifest_name(path):
        ev.append(E("identity.name", name, 0.5, SOURCE_MANIFEST, note=f"from {MANIFEST}"))
    return ev


def is_opaque_profile(profile) -> bool:
    try:
        return bool(profile.get("file.opaque"))
    except AttributeError:
        return False
