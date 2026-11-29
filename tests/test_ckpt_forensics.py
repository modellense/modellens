# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.10.0: weight forensics on PyTorch checkpoints (plan v0.10.0, T1-T11 and revisions R1-R5).

Checkpoints are written by tests/pickle_fixtures.py (an opcode writer independent of the reader) in three zip
layouts, and by the real torch.save (tests/golden, made by scripts/make_golden_checkpoints.py)."""
import hashlib
import json
import os
import struct
import subprocess
import sys
import tarfile
import tracemalloc
import zipfile
from pathlib import Path

import numpy as np
import pytest

from modellens import ckptio, forensics, tensorio
from pickle_fixtures import (Ops, View, malicious_pickle, state_dict_ckpt, write_data_ckpt, write_legacy_ckpt,
                             zip_with_pickle)

RNG = np.random.default_rng(0)
LAYOUTS = ["plain", "torch", "zip64"]
GOLDEN = Path(__file__).parent / "golden"


def arrays():
    return {"layers.0.attn.weight": RNG.standard_normal((48, 32)).astype(np.float32),
            "layers.0.attn.bias": RNG.standard_normal(48).astype(np.float32),
            "layers.1.mlp.weight": RNG.standard_normal((64, 48)).astype(np.float32),
            "layers.1.mlp.bias": RNG.standard_normal(64).astype(np.float32),
            "norm.running_var": np.abs(RNG.standard_normal(32)).astype(np.float32) + 0.1,
            "steps": np.array([7], dtype=np.int64)}


def arrays_big():
    """12 layers: a one-row edit stays under SURGICAL_TENSORS (lesson 2: size test models to the thresholds)."""
    out = {}
    for i in range(12):
        out[f"layers.{i}.mlp.weight"] = RNG.standard_normal((64, 48)).astype(np.float32)
        out[f"layers.{i}.mlp.bias"] = RNG.standard_normal(64).astype(np.float32)
    return out


def twin(tmp_path, arrs, name="m"):
    d = tmp_path / f"{name}_st"
    d.mkdir()
    tensorio.save(d / "model.safetensors", arrs)
    return d


def strip(rep):
    out = {}
    for t in rep["tensors"]:
        out[t["name"]] = {k: v for k, v in t.items() if k not in ("name",)}
    return out


def close(a, b, rtol=1e-6):
    if isinstance(a, dict):
        assert a.keys() == b.keys()
        for k in a:
            close(a[k], b[k], rtol)
    elif isinstance(a, float) and isinstance(b, float):
        assert a == pytest.approx(b, rel=rtol, abs=1e-12)
    else:
        assert a == b


# ---------------------------------------------------------------- T1, T2: same numbers as safetensors
@pytest.mark.parametrize("layout", LAYOUTS)
def test_0100_T1_inspect_equals_safetensors(tmp_path, layout):
    arrs = arrays()
    ck = state_dict_ckpt(tmp_path / "m.pt", arrs, layout=layout)
    r_ck, r_st = forensics.inspect(ck), forensics.inspect(twin(tmp_path, arrs))
    assert r_ck["format"] == "pytorch checkpoint" and r_st["format"] == "safetensors"
    close(strip(r_ck), strip(r_st))
    assert r_ck["anomalies"] == r_st["anomalies"] and r_ck["totals"] == r_st["totals"]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_0100_T2_diff_labels_equal_safetensors(tmp_path, layout):
    base = arrays()
    ck_a = state_dict_ckpt(tmp_path / "a.pt", base, layout=layout)
    assert forensics.diff(ck_a, twin(tmp_path, base, "a"))["summary"]["label"] == "identical"
    w = base["layers.0.attn.weight"]
    u, v = RNG.standard_normal((48, 1)), RNG.standard_normal((1, 32))
    cases = {
        "row": {**base, "layers.0.attn.weight": np.vstack([w[:1] + 0.5, w[1:]]).astype(np.float32)},
        "rank1": {**base, "layers.0.attn.weight": (w + 0.3 * u @ v).astype(np.float32)},
        "dense": {k: (x + 0.05 * RNG.standard_normal(x.shape)).astype(x.dtype) if x.dtype.kind == "f" else x
                  for k, x in base.items()},
    }
    for name, arrs in cases.items():
        ck_b = state_dict_ckpt(tmp_path / f"{name}.pt", arrs, layout=layout)
        got = forensics.diff(ck_a, ck_b)
        want = forensics.diff(twin(tmp_path, base, f"{name}a"), twin(tmp_path, arrs, f"{name}b"))
        assert got["summary"]["label"] == want["summary"]["label"], name
        for k in ("weights_changed", "tensors_changed", "layers_touched", "scope"):
            assert got["summary"][k] == want["summary"][k], (name, k)
        assert got["format_a"] == got["format_b"] == "pytorch checkpoint"
    big = arrays_big()
    a = state_dict_ckpt(tmp_path / "big_a.pt", big, layout=layout)
    w = big["layers.3.mlp.weight"]
    b = state_dict_ckpt(tmp_path / "big_b.pt", {**big, "layers.3.mlp.weight": np.vstack([w[:1] + 0.5, w[1:]])},
                        layout=layout)
    row = forensics.diff(a, b)["summary"]
    assert row["label"] == "surgical" and row["tensors_changed"] == 1 and row["layers_touched"] == [3]


def test_0100_T2_precision_change_matches(tmp_path):
    base = {"layers.0.w": RNG.standard_normal((64, 64)).astype(np.float32)}
    half = {"layers.0.w": base["layers.0.w"].astype(np.float16)}
    got = forensics.diff(state_dict_ckpt(tmp_path / "a.pt", base), state_dict_ckpt(tmp_path / "b.pt", half))
    want = forensics.diff(twin(tmp_path, base, "a"), twin(tmp_path, half, "b"))
    assert got["summary"]["label"] == want["summary"]["label"] == "precision_change"


# ---------------------------------------------------------------- T3: folders, skipping, names
def test_0100_T3_folder_skips_training_state_and_non_pickles(tmp_path):
    from modellens.service import ModelLens
    d = tmp_path / "sb"
    d.mkdir()
    state_dict_ckpt(d / "embedding_model.ckpt", {"blocks.0.conv.weight": RNG.standard_normal((8, 4, 3)).astype(np.float32),
                                                 "blocks.0.norm.running_var": np.ones(8, np.float32)})
    state_dict_ckpt(d / "classifier.ckpt", {"weight": RNG.standard_normal((5, 8)).astype(np.float32)})
    state_dict_ckpt(d / "optimizer.ckpt", {"state.0.exp_avg": np.ones((99, 99), np.float32)})
    state_dict_ckpt(d / "brain.ckpt", {"step": np.array([3], np.int64)})
    (d / "notes.bin").write_bytes(b"not a pickle at all")
    rep = forensics.inspect(d)
    names = {t["name"] for t in rep["tensors"]}
    assert names == {"blocks.0.conv.weight", "blocks.0.norm.running_var", "weight"}
    skipped = {s["file"]: s["reason"] for s in rep["skipped"]}
    assert set(skipped) == {"optimizer.ckpt", "brain.ckpt", "notes.bin"}
    assert "training state" in skipped["optimizer.ckpt"] and "not a pickle" in skipped["notes.bin"]
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    (p,) = lens.scan(str(d))
    assert rep["totals"]["parameters"] == p.get("architecture.parameters")


def test_0100_T3_shared_names_get_file_prefixes(tmp_path):
    d = tmp_path / "two"
    d.mkdir()
    state_dict_ckpt(d / "encoder.ckpt", {"weight": np.ones((2, 2), np.float32)})
    state_dict_ckpt(d / "decoder.ckpt", {"weight": np.zeros((2, 2), np.float32), "bias": np.zeros(2, np.float32)})
    names = {t["name"] for t in forensics.inspect(d)["tensors"]}
    assert names == {"encoder.weight", "decoder.weight", "decoder.bias"}


def test_0100_T3_shards_compare_with_safetensors_and_reshards(tmp_path):
    arrs = arrays()
    keys = list(arrs)
    a, b = tmp_path / "hf_bin", tmp_path / "resharded"
    a.mkdir(), b.mkdir()
    state_dict_ckpt(a / "pytorch_model-00001-of-00002.bin", {k: arrs[k] for k in keys[:3]})
    state_dict_ckpt(a / "pytorch_model-00002-of-00002.bin", {k: arrs[k] for k in keys[3:]})
    state_dict_ckpt(b / "pytorch_model.bin", arrs, layout="torch")
    assert forensics.diff(a, b)["summary"]["label"] == "identical"
    assert forensics.diff(a, twin(tmp_path, arrs))["summary"]["label"] == "identical"


def test_0100_R11_explicit_training_state_file_is_read(tmp_path):
    f = state_dict_ckpt(tmp_path / "optimizer.pt", {"exp_avg": np.ones((3, 3), np.float32)})
    rep = forensics.inspect(f)
    assert [t["name"] for t in rep["tensors"]] == ["exp_avg"]
    assert any("training state" in n for n in rep.get("notes", []))


# ---------------------------------------------------------------- T4, T5: views and dtypes
@pytest.mark.parametrize("layout", LAYOUTS)
def test_0100_T4_strided_shared_and_offset_views(tmp_path, layout):
    m = RNG.standard_normal((3, 5)).astype(np.float32)
    base = (np.arange(12) * 0.5).astype(np.float32)
    e = RNG.standard_normal(3).astype(np.float32)
    storages = {"m": m.reshape(-1), "base": base, "e": e}
    entries = {"layers.0.t": View("m", (5, 3), 0, (1, 5)), "first": View("base", (3,), 2),
               "second": View("base", (2, 3), 5), "expand": View("e", (4, 3), 0, (0, 1)),
               "scalar": View("base", (), 7, ()), "empty": View("base", (0, 4), 0)}
    f = write_data_ckpt(tmp_path / "v.pt", storages, entries, layout=layout)
    idx = ckptio.CheckpointIndex(f)
    np.testing.assert_array_equal(idx.array("layers.0.t"), m.T)
    np.testing.assert_array_equal(idx.array("first"), base[2:5])
    np.testing.assert_array_equal(idx.array("second"), base[5:11].reshape(2, 3))
    np.testing.assert_array_equal(idx.array("expand"), np.broadcast_to(e, (4, 3)))
    assert idx.array("scalar").shape == () and float(idx.array("scalar")) == 3.5
    assert idx.array("empty").shape == (0, 4)
    rows = list(idx.row_blocks("layers.0.t", block_bytes=16))
    np.testing.assert_array_equal(np.concatenate([idx.array("layers.0.t", r) for r in rows]), m.T)
    forensics.inspect(f)          # every view goes through the statistics


def test_0100_T5_dtypes_bit_exact(tmp_path):
    arrs = {"f32": RNG.standard_normal(5).astype(np.float32), "f64": RNG.standard_normal(5),
            "f16": RNG.standard_normal(5).astype(np.float16), "i64": np.arange(-2, 3, dtype=np.int64),
            "i32": np.arange(-2, 3, dtype=np.int32), "i16": np.arange(-2, 3, dtype=np.int16),
            "i8": np.arange(-2, 3, dtype=np.int8), "u8": np.arange(5, dtype=np.uint8),
            "bool": np.array([True, False, True])}
    bf = (RNG.standard_normal(5).astype(np.float32).view(np.uint32) >> 16).astype(np.uint16)
    storages = {k: v for k, v in arrs.items()}
    storages["bf16"] = bf
    entries = {k: View(k, (5,) if k != "bool" else (3,)) for k in storages}
    pid = {"bf16": lambda o: o.mark().s("storage").glob("torch", "BFloat16Storage").s("bf16").s("cpu").i(5)
           .raw(b"t").put().raw(b"Q").put()}
    f = write_data_ckpt(tmp_path / "d.pt", storages, entries, pid_override=pid)
    idx = ckptio.CheckpointIndex(f)
    want_dt = {"f32": "F32", "f64": "F64", "f16": "F16", "i64": "I64", "i32": "I32", "i16": "I16", "i8": "I8",
               "u8": "U8", "bool": "BOOL", "bf16": "BF16"}
    for k, dt in want_dt.items():
        assert idx.dtype(k) == dt
        raw = idx.raw(k)
        want = bf if k == "bf16" else arrs[k]
        assert raw.tobytes() == want.astype(want.dtype.newbyteorder("<")).tobytes(), k
    np.testing.assert_array_equal(idx.array("bf16"), tensorio.bf16_to_f32(bf))


def test_0100_T5_noncontiguous_half_diff(tmp_path):
    m = RNG.standard_normal((6, 4)).astype(np.float16)
    m2 = m.copy()
    m2[2, 1] += np.float16(1)
    fa = write_data_ckpt(tmp_path / "a.pt", {"m": m.reshape(-1)}, {"layers.0.w": View("m", (4, 6), 0, (1, 4))})
    fb = write_data_ckpt(tmp_path / "b.pt", {"m": m2.reshape(-1)}, {"layers.0.w": View("m", (4, 6), 0, (1, 4))})
    t = forensics.diff(fa, fb)["tensors"]["layers.0.w"]
    assert t["changed"] == 1


# ---------------------------------------------------------------- R1: tensor completeness
def test_0100_R1_tied_weights_load(tmp_path):
    e = RNG.standard_normal((10, 4)).astype(np.float32)
    f = write_data_ckpt(tmp_path / "tied.bin", {"0": e.reshape(-1)},
                        {"embed.weight": View("0", (10, 4)), "lm_head.weight": View("0", (10, 4))},
                        memo_tied={"lm_head.weight": "embed.weight"})
    idx = ckptio.CheckpointIndex(f)
    np.testing.assert_array_equal(idx.array("lm_head.weight"), e)
    np.testing.assert_array_equal(idx.array("embed.weight"), e)


def test_0100_R1_parameters_load(tmp_path):
    f = state_dict_ckpt(tmp_path / "p.pt", {"weight": np.ones((2, 3), np.float32)}, parameter=True)
    assert ckptio.CheckpointIndex(f).names() == ["weight"]


def refused(path, *words):
    with pytest.raises(ckptio.CheckpointRefused) as ei:
        ckptio.CheckpointIndex(path)
    msg = str(ei.value)
    assert Path(path).name in msg or Path(path).is_dir(), msg
    for w in words:
        assert w in msg, msg
    return msg


def test_0100_R1_unreachable_tensor_refused(tmp_path):
    def stray(o):          # a rebuilt tensor that the state dict never reaches (POP after the rebuild)
        from pickle_fixtures import _view_pickle
        _view_pickle(o, "FloatStorage", View("0", (2,)), 2)
        o.raw(b"0")
    f = write_data_ckpt(tmp_path / "s.pt", {"0": np.ones(2, np.float32)}, {"w": View("0", (2,))}, prefix_pickle=stray)
    refused(f, "not reachable")


# ---------------------------------------------------------------- T6: refusals (fail closed)
def _pid(key="0", cls="FloatStorage", numel=4, extra=None, items=None):
    def emit(o):
        o.mark()
        if items is not None:
            items(o)
        else:
            o.s("storage").glob("torch", cls)
            o.s(key) if isinstance(key, str) else o.i(key)
            o.s("cpu").i(numel)
            if extra:
                o.s(extra)
        o.raw(b"t").put().raw(b"Q").put()
    return emit


def four(tmp_path, name="c.pt", **kw):
    return write_data_ckpt(tmp_path / name, {"0": np.arange(4, dtype=np.float32)}, {"w": View("0", (4,))}, **kw)


def _rewrite(src, dst, change):
    """Copy a zip record by record; change(name, bytes, zipinfo) -> (bytes, compress_type) or None to drop."""
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(dst, "w") as zo:
        for i in zi.infolist():
            r = change(i.filename, zi.read(i))
            if r is not None:
                zo.writestr(i.filename, r[0], compress_type=r[1])
    return dst


@pytest.mark.parametrize("case,words", [
    ("os_system", ["os.system"]), ("exec", ["builtins.exec"]),
])
def test_0100_T6_unsafe_globals_refused(tmp_path, case, words):
    sentinel = tmp_path / "PWNED"
    f = zip_with_pickle(tmp_path / f"{case}.pt", malicious_pickle(case, sentinel))
    refused(f, *words)
    assert not sentinel.exists()


def test_0100_T6_module_and_other_globals_refused(tmp_path):
    def mod(o):
        o.glob("torch.nn.modules.linear", "Linear").raw(b")\x81").raw(b"0")      # NEWOBJ then POP
    refused(four(tmp_path, prefix_pickle=mod), "torch.nn.modules.linear.Linear")


def test_0100_T6_formats_refused(tmp_path):
    refused(write_legacy_ckpt(tmp_path / "legacy.pt", {"w": ("FloatStorage", (2,))}), "legacy")
    t = tmp_path / "old.tar"
    src = tmp_path / "pickle"
    src.write_bytes(Ops().i(1).stop())
    with tarfile.open(t, "w") as tf:
        tf.add(src, arcname="pickle")
    refused(t, "legacy")
    ts = four(tmp_path, "ts.pt", extra_records={"archive/constants.pkl": Ops().i(1).stop(),
                                               "archive/code/__torch__.py": b"x"})
    refused(ts, "torchscript")


def test_0100_T6_record_problems_refused(tmp_path):
    good = four(tmp_path)
    refused(_rewrite(good, tmp_path / "deflate.pt",
                     lambda n, b: (b, zipfile.ZIP_DEFLATED if "/data/" in n else zipfile.ZIP_STORED)), "compressed")
    refused(_rewrite(good, tmp_path / "missing.pt", lambda n, b: None if n.endswith("data/0") else (b, 0)),
            "missing")
    refused(_rewrite(good, tmp_path / "short.pt", lambda n, b: (b[:-4] if n.endswith("data/0") else b, 0)),
            "bytes")
    refused(four(tmp_path, "big.pt", extra_records={"archive/byteorder": b"big"}), "big-endian")
    refused(four(tmp_path, "odd.pt", extra_records={"archive/byteorder": b"middle"}), "byteorder")
    dup = four(tmp_path, "dup.pt")
    with pytest.warns(UserWarning), zipfile.ZipFile(dup, "a") as z:
        z.writestr("archive/data/0", b"\0" * 16)
    refused(dup, "duplicate")


def test_0100_T6_crc_mismatch_refused(tmp_path):
    f = four(tmp_path)
    data = bytearray(f.read_bytes())
    with zipfile.ZipFile(f) as z:
        i = z.getinfo("archive/data/0")
    nl, el = struct.unpack("<HH", data[i.header_offset + 26:i.header_offset + 30])
    data[i.header_offset + 30 + nl + el] ^= 0xFF
    f.write_bytes(bytes(data))
    refused(f, "CRC")


def test_0100_T6_prepended_bytes_refused(tmp_path):
    f = four(tmp_path)
    p = tmp_path / "pre.pt"
    p.write_bytes(b"JUNK" * 8 + f.read_bytes())
    refused(p, "offset")


def test_0100_T6_overlapping_record_refused(tmp_path):
    f = four(tmp_path, extra_records={"archive/extra": b"x" * 8})
    data = bytearray(f.read_bytes())
    pos = data.find(b"PK\x01\x02")
    while pos != -1:
        nl = struct.unpack("<H", data[pos + 28:pos + 30])[0]
        if data[pos + 46:pos + 46 + nl] == b"archive/extra":
            data[pos + 20:pos + 28] = struct.pack("<II", 30, 30)    # runs into the central directory
        pos = data.find(b"PK\x01\x02", pos + 4)
    f.write_bytes(bytes(data))
    refused(f, "overlap")


@pytest.mark.parametrize("name,kw,words", [
    ("offset", {"entries": {"w": View("0", (4,), offset=2)}}, ["outside"]),
    ("negstride", {"entries": {"w": View("0", (4,), 3, (-1,))}}, ["stride"]),
    ("dotdot", {"pid": _pid(key="../x")}, ["storage"]),
    ("slash", {"pid": _pid(key="a/b")}, ["storage"]),
    ("intkey", {"pid": _pid(key=5)}, ["storage"]),
    ("fourtuple", {"pid": _pid(items=lambda o: o.s("storage").glob("torch", "FloatStorage").s("0").s("cpu"))},
     ["storage"]),
    ("sixtuple", {"pid": _pid(extra="x")}, ["storage"]),
    ("complex", {"pid": _pid(cls="ComplexFloatStorage", numel=2)}, ["ComplexFloatStorage"]),
    ("lookalike", {"pid": _pid(items=lambda o: o.s("storage").glob("torch.nn.modules.linear", "FloatStorage")
                                                .s("0").s("cpu").i(4))}, ["FloatStorage"]),
    ("numel", {"pid": _pid(numel=9)}, ["bytes"]),
])
def test_0100_T6_tensor_problems_refused(tmp_path, name, kw, words):
    entries = kw.get("entries", {"w": View("0", (4,))})
    pid = {"w": kw["pid"]} if "pid" in kw else None
    f = write_data_ckpt(tmp_path / f"{name}.pt", {"0": np.arange(4, dtype=np.float32)}, entries, pid_override=pid)
    refused(f, *words)


def test_0100_T6_storage_conflict_refused(tmp_path):
    f = write_data_ckpt(tmp_path / "conf.pt", {"0": np.arange(4, dtype=np.float32)},
                        {"a": View("0", (4,)), "b": View("0", (2,))},
                        pid_override={"b": _pid(cls="HalfStorage", numel=8)})
    refused(f, "storage 0")


def test_0100_T6_budgets(tmp_path, monkeypatch):
    big = write_data_ckpt(tmp_path / "blow.pt", {"0": np.ones(1, np.float32)},
                          {"w": View("0", (10 ** 6, 10 ** 4), 0, (0, 0))})
    refused(big, "elements")
    monkeypatch.setattr(ckptio, "MAX_ENTRIES", 2)
    refused(four(tmp_path), "entries")


def test_0100_T6_nothing_left_refused(tmp_path):
    d = tmp_path / "only_state"
    d.mkdir()
    state_dict_ckpt(d / "optimizer.ckpt", {"x": np.ones(2, np.float32)})
    refused(d, "no tensors")


def test_0100_T6_file_changed_while_read_refused(tmp_path, monkeypatch):
    f = four(tmp_path)
    real = ckptio.read_checkpoint

    def swap(p):
        info = real(p)
        os.utime(f, ns=(1, 1))
        return info
    monkeypatch.setattr(ckptio, "read_checkpoint", swap)
    refused(f, "changed")


def test_0100_T6_golden_module_and_legacy_refused():
    spec = json.loads((GOLDEN / "expected.json").read_text())
    for name in spec["refused"]:
        refused(GOLDEN / name)


# ---------------------------------------------------------------- T7, T8: never unpickles, never writes
def test_0100_T7_parent_never_unpickles(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    state_dict_ckpt(d / "a.ckpt", arrays(), layout="torch")
    state_dict_ckpt(d / "b.ckpt", {"x": np.ones(3, np.float32)})
    sentinel = tmp_path / "PWNED"
    zip_with_pickle(tmp_path / "evil.pt", malicious_pickle("os_system", sentinel))
    stub = tmp_path / "stub"
    stub.mkdir()
    (stub / "torch.py").write_text("raise RuntimeError('torch imported')\n")
    code = f"""
import sys, zipfile
events = []
def hook(ev, args):
    if ev == "pickle.find_class" or (ev == "import" and args[0] == "torch"):
        events.append((ev, args[:2]))
sys.addaudithook(hook)
opened = []
real_open = zipfile.ZipFile.open
def spy(self, name, *a, **k):
    opened.append(getattr(name, "filename", name))
    return real_open(self, name, *a, **k)
zipfile.ZipFile.open = spy
from modellens import forensics, ckptio
forensics.inspect({str(d)!r})
forensics.diff({str(d)!r}, {str(d)!r})
try:
    ckptio.CheckpointIndex({str(tmp_path / 'evil.pt')!r})
except ckptio.CheckpointRefused:
    pass
assert not events, events
assert not [n for n in opened if n.endswith(".pkl")], opened
print("ok")
"""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(stub), str(Path(__file__).parents[1])])}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr[-2000:]
    assert not sentinel.exists()


def test_0100_T8_originals_unchanged(tmp_path):
    a = state_dict_ckpt(tmp_path / "a.pt", arrays(), layout="torch")
    b = state_dict_ckpt(tmp_path / "b.pt", arrays())
    before = {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in (a, b)}
    forensics.inspect(a)
    forensics.diff(a, b)
    assert {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in (a, b)} == before
    assert sorted(x.name for x in tmp_path.iterdir()) == ["a.pt", "b.pt"]


# ---------------------------------------------------------------- T9: CLI, API, service
def test_0100_T9_cli_and_api(tmp_path, monkeypatch):
    from click.testing import CliRunner
    from starlette.testclient import TestClient
    from modellens.api import create_app
    from modellens.cli import main
    from modellens.service import ModelLens
    d = tmp_path / "sb"
    d.mkdir()
    arrs = arrays()
    state_dict_ckpt(d / "embedding_model.ckpt", arrs)
    state_dict_ckpt(d / "optimizer.ckpt", {"x": np.ones(2, np.float32)})
    db = str(tmp_path / "t.db")
    r = CliRunner().invoke(main, ["--db", db, "inspect", str(d)])
    assert r.exit_code == 0 and "pytorch checkpoint" in r.output and "optimizer.ckpt" in r.output, r.output
    e = tmp_path / "sb2"
    e.mkdir()
    state_dict_ckpt(e / "embedding_model.ckpt", arrs)
    r = CliRunner().invoke(main, ["--db", db, "diff", str(d), str(e)])
    assert r.exit_code == 0 and "identical" in r.output, r.output
    monkeypatch.setenv("MODELLENS_SCAN_ROOTS", str(tmp_path))
    lens = ModelLens(tmp_path / "api.db", tmp_path / "o")
    (p,) = lens.scan(str(d))
    c = TestClient(create_app(lens))
    j = c.get(f"/models/{p.id}/inspect").json()
    assert j["format"] == "pytorch checkpoint" and j["totals"]["tensors"] == len(arrays())
    j = c.post("/diff", json={"a": str(d), "b": str(e)}).json()
    assert j["summary"]["label"] == "identical" and j["format_a"] == "pytorch checkpoint"
    assert j["skipped_a"] == [{"file": "optimizer.ckpt", "reason": "training state (skipped as scan does)"}]


def test_0100_R14_diff_with_checkpoint_parent_attaches(tmp_path):
    from modellens.service import ModelLens
    a, b = tmp_path / "parent", tmp_path / "child"
    a.mkdir(), b.mkdir()
    base = arrays_big()
    state_dict_ckpt(a / "model.ckpt", base)
    ch = dict(base)
    ch["layers.0.mlp.weight"] = np.vstack([base["layers.0.mlp.weight"][:1] + 1, base["layers.0.mlp.weight"][1:]])
    state_dict_ckpt(b / "model.ckpt", ch)
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    (pa,), (pb,) = lens.scan(str(a)), lens.scan(str(b))
    lens.diff(pa.id, pb.id, attach=True)          # what the plugin's MODELLENS_AUTO_DIFF path calls
    assert lens.get(pb.id).get("forensics.edit_type") == "surgical"


def test_0100_safetensors_folder_unchanged(tmp_path):
    """A folder with safetensors (even beside checkpoints) keeps 0.9 behaviour; the error for an empty folder too."""
    arrs = arrays()
    d = twin(tmp_path, arrs)
    state_dict_ckpt(d / "extra.pt", {"x": np.ones(2, np.float32)})
    rep = forensics.inspect(d)
    assert rep["format"] == "safetensors" and {t["name"] for t in rep["tensors"]} == set(arrs)
    e = tmp_path / "empty"
    e.mkdir()
    with pytest.raises(ValueError, match="no .safetensors files"):
        forensics.inspect(e)


# ---------------------------------------------------------------- T10: real torch.save
def test_0100_T10_golden_values_equal_torch():
    spec = json.loads((GOLDEN / "expected.json").read_text())
    names = [n for n in spec["files"] if (GOLDEN / f"{n}.expected.safetensors").exists()]
    assert len(names) >= 5
    for name in names:
        idx = ckptio.CheckpointIndex(GOLDEN / name)
        want = tensorio.TensorIndex(GOLDEN / f"{name}.expected.safetensors")
        assert idx.names() == want.names(), name
        scalar = False
        for t in want.names():
            # tensorio.save writes a 0-d array as shape [1] (np.ascontiguousarray); torch keeps shape []
            scalar |= idx.shape(t) == [] and want.shape(t) == [1]
            assert idx.shape(t) == want.shape(t) or (idx.shape(t) == [] and want.shape(t) == [1]), (name, t)
            assert idx.dtype(t) == want.dtype(t), (name, t)
            got = np.asarray(idx.raw(t)).reshape(want.shape(t))
            np.testing.assert_array_equal(got, np.asarray(want.raw(t)), err_msg=f"{name}:{t}")
        if not scalar:
            label = forensics.diff(GOLDEN / name, GOLDEN / f"{name}.expected.safetensors")["summary"]["label"]
            assert label == "identical", name


# ---------------------------------------------------------------- T11: memory
def test_0100_T11_memory_is_blocked(tmp_path):
    w = RNG.standard_normal((2048, 8192)).astype(np.float32)
    a = state_dict_ckpt(tmp_path / "a.pt", {"w": w}, layout="torch")
    w[:, :3] += 1.0
    b = state_dict_ckpt(tmp_path / "b.pt", {"w": w}, layout="torch")
    del w
    tracemalloc.start()
    r = forensics.diff(a, b, block_bytes=1 << 20)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert r["tensors"]["w"]["changed_cols"] == 3
    assert peak < 32 * 2**20, f"peak {peak / 2**20:.1f} MB for a 64 MB tensor"


def test_0100_zero_dim_tensors_in_diff(tmp_path):
    """Found on the real ECAPA folder: BatchNorm `num_batches_tracked` is 0-d and diff indexed it with rows."""
    w = RNG.standard_normal((4, 4)).astype(np.float32)
    s = {"w": w.reshape(-1), "n": np.array([5], np.int64), "f": np.array([1.5], np.float32)}
    e = {"w": View("w", (4, 4)), "bn.num_batches_tracked": View("n", (), 0, ()), "bn.eps": View("f", (), 0, ())}
    a = write_data_ckpt(tmp_path / "a.pt", s, e)
    assert forensics.diff(a, a)["summary"]["label"] == "identical"
    b = write_data_ckpt(tmp_path / "b.pt", {**s, "n": np.array([6], np.int64), "f": np.array([2.5], np.float32)}, e)
    r = forensics.diff(a, b)
    assert r["tensors"]["bn.num_batches_tracked"]["changed"] == 1 and r["tensors"]["bn.eps"]["changed"] == 1
    assert r["tensors"]["w"]["changed"] == 0


# ---------------------------------------------------------------- v0.10.0 work review
def test_0100_W1_hf_cache_single_file_through_a_blob_symlink(tmp_path):
    """Review W1: snapshots/<rev>/x.bin is a symlink to blobs/<sha> (no extension); service resolved the path."""
    from click.testing import CliRunner
    from modellens.cli import main
    blobs = tmp_path / "blobs"
    blobs.mkdir()
    state_dict_ckpt(blobs / "4f2a9c", {"w": np.ones((3, 3), np.float32)})
    snap = tmp_path / "snapshots" / "abc"
    snap.mkdir(parents=True)
    (snap / "pytorch_model.bin").symlink_to(blobs / "4f2a9c")
    (snap / "optimizer.pt").symlink_to(blobs / "4f2a9c")
    db = str(tmp_path / "t.db")
    r = CliRunner().invoke(main, ["--db", db, "inspect", str(snap / "pytorch_model.bin")])
    assert r.exit_code == 0 and "pytorch checkpoint" in r.output, r.output
    r = CliRunner().invoke(main, ["--db", db, "diff", str(snap / "pytorch_model.bin"), str(blobs / "4f2a9c")])
    assert r.exit_code == 0 and "identical" in r.output, r.output
    r = CliRunner().invoke(main, ["--db", db, "inspect", str(snap / "optimizer.pt")])
    assert r.exit_code == 0 and "training state" in r.output, r.output


def _zip_entries(tmp_path, n):
    p = tmp_path / "many.pt"
    write_data_ckpt(p, {"0": np.ones(4, np.float32)}, {"w": View("0", (4,))},
                    extra_records={f"archive/x{i}": b"" for i in range(n)})
    return p


def _set_eocd_count(p, count):
    data = bytearray(p.read_bytes())
    pos = data.rfind(b"PK\x05\x06")
    data[pos + 8:pos + 12] = struct.pack("<HH", count, count)
    p.write_bytes(bytes(data))


def test_0100_W2_entry_cap_uses_directory_size(tmp_path, monkeypatch):
    p = _zip_entries(tmp_path, 20)
    _set_eocd_count(p, 2)
    monkeypatch.setattr(ckptio, "MAX_ENTRIES", 10)
    refused(p, "entries")


def test_0100_W2_entry_count_must_match_the_directory(tmp_path):
    p = _zip_entries(tmp_path, 3)
    _set_eocd_count(p, 4)
    refused(p, "entries")
    q = _zip_entries(tmp_path, 3)
    _set_eocd_count(q, 0)
    refused(q, "entries")


def test_0100_W3_huge_stride_on_a_size_one_dimension(tmp_path):
    a = np.arange(4, dtype=np.float32)
    f = write_data_ckpt(tmp_path / "s.pt", {"0": a}, {"w": View("0", (1, 4), 0, (2 ** 62, 1))})
    np.testing.assert_array_equal(ckptio.CheckpointIndex(f).array("w"), a.reshape(1, 4))
    g = write_data_ckpt(tmp_path / "t.pt", {"0": a}, {"w": View("0", (2, 2), 0, (2 ** 62, 1))})
    refused(g)


def test_0100_W4_identity_includes_ctime(tmp_path, monkeypatch):
    f = four(tmp_path)
    real = ckptio.read_checkpoint

    def rewrite(p):
        info = real(p)
        st = os.stat(f)
        data = f.read_bytes()
        f.write_bytes(data)                                    # same bytes, same size: only ctime differs
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
        return info
    monkeypatch.setattr(ckptio, "read_checkpoint", rewrite)
    refused(f, "changed")


def test_0100_W5_zip_without_pickle_in_a_folder_is_skipped(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    state_dict_ckpt(d / "model.ckpt", {"w": np.ones(3, np.float32)})
    with zipfile.ZipFile(d / "assets.bin", "w") as z:
        z.writestr("readme.txt", "x")
    rep = forensics.inspect(d)
    assert [s["file"] for s in rep["skipped"]] == ["assets.bin"]


def test_0100_W6_truncated_name_refused(tmp_path):
    f = state_dict_ckpt(tmp_path / "long.pt", {"x" * 300: np.ones(2, np.float32)})
    refused(f, "truncated")


def test_0100_W7_W9_index_closes(tmp_path):
    import warnings
    f = four(tmp_path)
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        with ckptio.CheckpointIndex(f) as idx:
            assert idx.names() == ["w"]
        forensics.inspect(f)
        forensics.diff(f, f)
        notpk = tmp_path / "n.bin"
        notpk.write_bytes(b"plain text")
        with pytest.raises(ckptio.CheckpointRefused):
            ckptio.CheckpointIndex(notpk)
        import gc
        gc.collect()


def test_0100_W8_long_byteorder_record_is_malformed(tmp_path):
    refused(four(tmp_path, extra_records={"archive/byteorder": b"little" * 5}), "byteorder")


def _patch_central(p, name, fn):
    data = bytearray(p.read_bytes())
    pos = data.find(b"PK\x01\x02")
    while pos != -1:
        nl = struct.unpack("<H", data[pos + 28:pos + 30])[0]
        if data[pos + 46:pos + 46 + nl] == name.encode():
            fn(data, pos)
        pos = data.find(b"PK\x01\x02", pos + 4)
    p.write_bytes(bytes(data))
    return p


def test_0100_W10_more_zip_refusals(tmp_path):
    def enc(data, pos):
        data[pos + 8] |= 0x01
    refused(_patch_central(four(tmp_path, "enc.pt"), "archive/data/0", enc), "encrypted")
    bad = four(tmp_path, "bad.pt")
    _rewrite(bad, tmp_path / "bad2.pt", lambda n, b: (b"\x80\x02}q\x00(X\x01" if n.endswith("data.pkl") else b, 0))
    refused(tmp_path / "bad2.pt")
    shared = four(tmp_path, "shared.pt", extra_records={"archive/extra": b"y" * 16})
    with zipfile.ZipFile(shared) as z:
        ho = z.getinfo("archive/data/0").header_offset

    def same(data, pos):
        data[pos + 42:pos + 46] = struct.pack("<I", ho)
    refused(_patch_central(shared, "archive/extra", same))
    past = four(tmp_path, "past.pt")
    data = bytearray(past.read_bytes())
    pos = data.rfind(b"PK\x05\x06")
    data[pos + 16:pos + 20] = struct.pack("<I", len(data) + 100)
    past.write_bytes(bytes(data))
    refused(past)
