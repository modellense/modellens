# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.64.0 (plan): a bounded, read-only listing of the one well-understood
opaque container shape, "v3" (seen in some vendors' bundled `.model` files: `<u32 total_size ==
file size><u32 version == 3><28 B reserved 0><u32 count><count × u32 section_len>` then `count` named
sections). This is an INVENTORY only: section names, sizes and an entropy/text class per section.
Nothing is decrypted, executed or kept beyond the names, sizes and classes; section bodies are only
sampled (a window) to classify entropy. Pure and never raises (its one entry point catches
everything). Widens the 0.58.0 "first 64 KiB only" read to capped `pread` sampling, ≤ MAX_BYTES total.
"""
from __future__ import annotations

import math
import struct
from collections import Counter
from typing import Callable

VERSION = 3
TABLE_OFF = 0x28            # count at 0x24, the length table starts here
MAX_SECTIONS = 256
MAX_NAME = 64
WINDOW = 64 * 1024
MAX_BYTES = 8 * 1024 * 1024  # total bytes sampled across all sections (names + windows)
TEXT_RATIO = 0.90
SCRIPT_LABEL = "packed script (not weights)"
# mirror the opaque thresholds without importing it at module load (opaque imports this module)
ENTROPY_HIGH = 7.95
ENTROPY_MIN_BYTES = 16 * 1024


def _entropy(win: bytes) -> float:
    n = len(win)
    counts = Counter(win)
    h = -sum(c / n * math.log2(c / n) for c in counts.values())
    return h + (len(counts) - 1) / (2 * n * math.log(2))      # Miller-Madow


def _classify(win: bytes) -> str:
    """'text' | 'high-entropy' | 'low-entropy' | 'unknown' (window below ENTROPY_MIN_BYTES). A statistic
    on a sampled window, never proof of encryption: high entropy means encrypted OR compressed."""
    if len(win) < ENTROPY_MIN_BYTES:
        return "unknown"
    printable = sum(1 for c in win if c in (9, 10, 13) or 32 <= c < 127)
    if printable / len(win) >= TEXT_RATIO:
        return "text"
    return "high-entropy" if _entropy(win) >= ENTROPY_HIGH else "low-entropy"


def _name(raw: bytes) -> str | None:
    """The leading NUL-terminated printable-ASCII run of a section, scrubbed/escaped/cut. None if absent."""
    cut = raw.split(b"\x00", 1)[0][:MAX_NAME]
    if not cut or any(not (c == 9 or 32 <= c < 127) for c in cut):
        return None
    from .. import secrets
    from .endpoint import escape_control
    text = escape_control(secrets.scrub(cut.decode("latin-1")))[:MAX_NAME].strip()
    return text or None


def _section(pread: Callable[[int, int], bytes], off: int, size_bytes: int, budget: list) -> dict:
    name = None
    if budget[0] > 0:
        raw = pread(off, min(MAX_NAME + 1, size_bytes, budget[0]))
        budget[0] -= len(raw)
        name = _name(raw)
    klass = "unknown"
    start = off + size_bytes // 2            # past the name + zero padding at the front
    want = min(WINDOW, off + size_bytes - start)
    if want >= ENTROPY_MIN_BYTES and budget[0] >= ENTROPY_MIN_BYTES:
        win = pread(start, min(want, budget[0]))
        budget[0] -= len(win)
        klass = _classify(win)
    return {"name": name, "size": size_bytes, "class": klass}


def read_v3(pread: Callable[[int, int], bytes], size: int) -> dict | None:
    """Parse the v3 container through `pread(offset, n)` (must never return bytes past `size`). Returns
    {"shape": "v3", "sections": [{"name", "size", "class"}, …]} or None (not v3 / malformed). Every length
    is checked against the remaining bytes before any read; at most MAX_SECTIONS sections and MAX_BYTES
    sampled. Never raises."""
    try:
        if size < TABLE_OFF + 4 or size > 0xFFFFFFFF:
            return None
        hdr = pread(0, TABLE_OFF)
        if len(hdr) < TABLE_OFF:
            return None
        total, version = struct.unpack_from("<II", hdr, 0)
        if total != size or version != VERSION or hdr[8:0x24] != b"\x00" * 28:
            return None
        (count,) = struct.unpack_from("<I", hdr, 0x24)
        if not 1 <= count <= MAX_SECTIONS:
            return None
        table_end = TABLE_OFF + 4 * count
        if table_end > size:
            return None
        tbl = pread(TABLE_OFF, 4 * count)
        if len(tbl) < 4 * count:
            return None
        lens = struct.unpack_from(f"<{count}I", tbl, 0)
        budget = [MAX_BYTES]
        off, sections = table_end, []
        for length in lens:
            if off + length > size:            # length past EOF: fail closed
                return None
            sections.append(_section(pread, off, length, budget))
            off += length
        if off != size:                        # trailing bytes: not a clean v3 file
            return None
        return {"shape": "v3", "sections": sections}
    except Exception:  # noqa: BLE001 — a reader of untrusted bytes never raises
        return None
