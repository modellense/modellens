# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.64.0: bounded, read-only v3 container listing in the opaque inventory (plan).

Every fixture is made up here (random bytes, fake headers, generated JS text); no real application file is read."""
from __future__ import annotations

import json
import os
import random
import struct
import time

import pytest

from click.testing import CliRunner

from modellens import cli, plugin_api
from modellens.detectors import container, opaque
from modellens.service import ModelLens


def rb(seed: int, n: int) -> bytes:
    return random.Random(seed).randbytes(n)


def low(n: int, seed: int = 0) -> bytes:
    r = random.Random(seed)
    return bytes(r.choice(b"abcd\x00\x01") for _ in range(n))


def jsish(n: int) -> bytes:
    base = b"const { CvColorCode } = require('./bach'); function run(x){ return x + 1; }\n"
    return (base * (n // len(base) + 1))[:n]


def section(name: bytes, body: bytes) -> bytes:
    """name, a NUL, then the body (what a real section looks like: a leading name then its payload)."""
    return name + b"\x00" + body


def v3(sections: list[bytes]) -> bytes:
    count = len(sections)
    table = struct.pack("<I", count) + b"".join(struct.pack("<I", len(s)) for s in sections)
    body = b"".join(sections)
    total = 8 + 28 + len(table) + len(body)
    return struct.pack("<II", total, 3) + b"\x00" * 28 + table + body


def pread_of(data: bytes):
    size = len(data)
    reads = {"n": 0}

    def pread(off: int, n: int) -> bytes:
        assert 0 <= off and n > 0 and off + n <= size, (off, n, size)   # never past the file
        reads["n"] += n
        return data[off:off + n]
    return pread, size, reads


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    return ModelLens(db_path=str(tmp_path / "t.db"))


def opaque_profiles(profiles):
    return [p for p in profiles if p.get("file.opaque")]


BIN = rb(1, 96 * 1024)
LO = low(96 * 1024, 2)
JS = jsish(96 * 1024)


# ---------------------------------------------------------------- AT1: read_v3 shape, names, sizes, classes

def test_at1_read_v3_names_sizes_classes():
    data = v3([section(b"weights", BIN), section(b"face_align", LO), section(b"script", JS)])
    pread, size, _ = pread_of(data)
    got = container.read_v3(pread, size)
    assert got is not None and got["shape"] == "v3"
    assert [s["name"] for s in got["sections"]] == ["weights", "face_align", "script"]
    assert [s["class"] for s in got["sections"]] == ["high-entropy", "low-entropy", "text"]
    assert all(s["size"] == len(section(n, b)) for s, (n, b) in
               zip(got["sections"], [(b"weights", BIN), (b"face_align", LO), (b"script", JS)]))


# ---------------------------------------------------------------- AT2: scan stores it; show prints the block

def test_at2_scan_and_show(lens, tmp_path):
    d = tmp_path / "models"
    d.mkdir()
    (d / "m.model").write_bytes(v3([section(b"weights", BIN), section(b"cfg", LO)]))
    got = opaque_profiles(lens.scan(str(d)))     # lens writes tmp_path/"t.db"
    assert len(got) == 1
    c = got[0].get("file.container")
    assert c and c["shape"] == "v3" and [s["name"] for s in c["sections"]] == ["weights", "cfg"]
    out = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "cli.db"), "scan", str(d)])
    assert out.exit_code == 0 and "1 model(s) found" in out.output and "opaque" in out.output
    shown = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "t.db"), "show", got[0].id])
    assert shown.exit_code == 0
    assert "container: v3 · 2 section(s)" in shown.output
    assert "weights" in shown.output and "high entropy (encrypted or compressed)" in shown.output
    assert "encrypted\n" not in shown.output.replace("or compressed", "")   # never the bare word "encrypted"


# ---------------------------------------------------------------- AT3: all-text file labelled a packed script

def test_at3_all_text_is_packed_script(lens, tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "s.model").write_bytes(v3([section(b"script", JS)]))
    (d / "mix.model").write_bytes(v3([section(b"script", JS), section(b"w", BIN)]))
    by = {os.path.basename(p.target.location): p for p in opaque_profiles(lens.scan(str(d)))}
    assert by["s.model"].get("architecture.format") == container.SCRIPT_LABEL
    # a mixed file keeps the 0.58.0 label but still carries the container
    assert by["mix.model"].get("architecture.format") != container.SCRIPT_LABEL
    assert by["mix.model"].get("file.container")


# ---------------------------------------------------------------- AT4: plain and non-v3 files untouched

def test_at4_safetensors_and_non_v3_untouched(lens, tmp_path):
    hf = tmp_path / "hf"
    hf.mkdir()
    hdr = json.dumps({"w": {"dtype": "F16", "shape": [1], "data_offsets": [0, 2]}}).encode()
    (hf / "model.safetensors").write_bytes(struct.pack("<Q", len(hdr)) + hdr + b"\x00\x00")
    loose = tmp_path / "loose"
    loose.mkdir()
    (loose / "r.model").write_bytes(rb(9, 80 * 1024))     # random: not v3, its own folder
    got = opaque_profiles(lens.scan(str(tmp_path)))
    assert len(got) == 1 and os.path.basename(got[0].target.location) == "r.model"
    assert got[0].get("file.container") is None


# ---------------------------------------------------------------- AT5: MEASURED_ONLY

def test_at5_refine_refuses_container(lens, tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "m.model").write_bytes(v3([section(b"weights", BIN)]))
    p = opaque_profiles(lens.scan(str(d)))[0]
    with pytest.raises(Exception):
        lens.correct(p.id, corrections={"file.container": {"shape": "v3", "sections": []}})
    lens.correct(p.id, corrections={"identity.name": "my name"})
    assert lens.get(p.id).get("identity.name") == "my name"
    assert lens.get(p.id).get("file.container")      # measured value kept


# ---------------------------------------------------------------- AT6: malformed input never raises, never over-reads

def test_at6_malformed_returns_none_never_overreads():
    bad = [
        b"",                                             # empty
        b"\x00" * 10,                                    # too short for a header
        struct.pack("<II", 999, 3) + b"\x00" * 28 + struct.pack("<I", 1) + b"\x00" * 100,  # size != file size
        struct.pack("<II", 44, 2) + b"\x00" * 28 + struct.pack("<I", 0),                   # version != 3
        v3([section(b"w", BIN)])[:50],                   # truncated body
    ]
    for data in bad:
        pread, size, _ = pread_of(data)
        assert container.read_v3(pread, size) is None
    # a length past EOF (lie in the table) → None, and pread is never asked past the file (asserted in pread_of)
    count = 1
    forged = struct.pack("<II", 8 + 28 + 4 + 4, 3) + b"\x00" * 28 + struct.pack("<I", count) + struct.pack("<I", 1 << 20)
    pread, size, _ = pread_of(forged)
    assert container.read_v3(pread, size) is None
    # a section too small for the window → class unknown (honours ENTROPY_MIN_BYTES)
    tiny = v3([section(b"w", low(4096))])
    pread, size, _ = pread_of(tiny)
    got = container.read_v3(pread, size)
    assert got["sections"][0]["class"] == "unknown"


# ---------------------------------------------------------------- AT7: time-boxed hostile input

@pytest.mark.quiet
def test_at7_hostile_input_bounded_and_fast():
    MiB = 1024 * 1024
    cases = [rb(42, 8 * MiB), b"\x00" * (8 * MiB)]
    # a v3 header claiming 256 sections, each small, over an 8 MiB file (every window sampled)
    n = 256
    seclen = (8 * MiB - 8 - 28 - 4 - 4 * n) // n
    body = (section(b"s", rb(7, seclen - 2)))[:seclen] * n
    forged = struct.pack("<II", 8 + 28 + 4 + 4 * n + len(body), 3) + b"\x00" * 28 + \
        struct.pack("<I", n) + struct.pack(f"<{n}I", *([seclen] * n)) + body
    cases.append(forged)
    start = time.monotonic()
    for data in cases:
        pread, size, reads = pread_of(data)
        got = container.read_v3(pread, size)
        assert got is None or len(got["sections"]) <= container.MAX_SECTIONS
        assert reads["n"] <= container.MAX_BYTES + 4 * container.MAX_SECTIONS + 1024   # names + windows, bounded
    assert time.monotonic() - start < 5.0


# ---------------------------------------------------------------- AT8: plugin_api.opaque_row and the GUI shape

def test_at8_opaque_row_carries_container(lens, tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "m.model").write_bytes(v3([section(b"weights", BIN), section(b"cfg", LO)]))
    (d / "r.model").write_bytes(rb(3, 80 * 1024))
    by = {os.path.basename(p.target.location): p for p in opaque_profiles(lens.scan(str(d)))}
    row = plugin_api.opaque_row(by["m.model"])
    assert row["container"]["shape"] == "v3" and len(row["container"]["sections"]) == 2
    assert plugin_api.opaque_row(by["r.model"])["container"] is None
