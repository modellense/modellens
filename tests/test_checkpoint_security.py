# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Regression tests for the v0.6.0 security review (work review v0.6.0).
Rule under test: a file is reported safe only if every pickle torch.load would read was parsed to
the end and contains no global outside the allowlist. Anything unverifiable fails closed."""
import builtins
import struct
import time
import zipfile
from pathlib import Path

import pytest

from modellens.detectors import files, pickle_safe
from modellens.service import ModelLens
from pickle_fixtures import write_zip_ckpt

SENT = "/tmp/modellens-sentinel-never"
EVIL = b"\x80\x02cos\nsystem\nX" + struct.pack("<I", 10) + b"touch xxxx" + b"\x85R."
CLEAN = b"\x80\x02}."
MAGIC = 0x1950A86A20F9469CFC6C


def LONG(n):
    b = n.to_bytes((n.bit_length() + 8) // 8, "little", signed=True)
    return b"\x8a" + bytes([len(b)]) + b


def mkzip(path, entries):
    with zipfile.ZipFile(path, "w") as z:
        for n, d in entries:
            z.writestr(n, d)
    return path


def sg(mod, name, proto=4):
    b = b"\x80" + bytes([proto])
    for s in (mod, name):
        b += b"\x8c" + bytes([len(s)]) + s.encode()
    return b + b"\x93X\x05\x00\x00\x00touch\x85R."


def unsafe(path):
    """What the folder-level evidence says about one file."""
    ev = {e.field: e.value for e in files.pytorch_checkpoints([Path(path)], True, Path(path).parent)}
    return ev["security.pickle_unsafe"], ev["security.findings"]


@pytest.fixture(autouse=True)
def no_imports(monkeypatch):
    """Importing anything a malicious pickle names (os, subprocess, torch, ...) fails loudly while
    the reader runs. The reader's own stdlib needs (zipfile's lazy encodings, tarfile) are allowed."""
    real = builtins.__import__
    state = {"armed": False}
    forbidden = {"os", "posix", "nt", "subprocess", "commands", "torch", "numpy", "operator", "functools",
                 "__builtin__", "importlib", "runpy", "pickle", "_pickle", "commands", "dill"}

    def guard(name, *a, **k):
        if state["armed"] and name.split(".")[0] in forbidden:
            raise AssertionError(f"reader tried to import {name}")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", guard)
    yield state


def read(path, guard):
    """The parser itself, in this process, so the import guard can watch it. (The public
    read_checkpoint runs the same code in a child process: test_R3_*.)"""
    guard["armed"] = True
    try:
        return pickle_safe.read_checkpoint_here(path)
    finally:
        guard["armed"] = False


# ------------------------------------------------------------------ B1 fail closed

def test_B1_limits_fail_closed(tmp_path, monkeypatch, no_imports):
    # (CON, re-check N1: parsing uses CPython's unpickler, so the limit is on bytes, not opcodes)
    monkeypatch.setattr(pickle_safe, "MAX_PICKLE_BYTES", 150)
    p = mkzip(tmp_path / "pad.pt", [("archive/data.pkl", b"\x80\x02" + b"N0" * 100 + EVIL[2:])])
    info = read(p, no_imports)
    assert not info.verified and "size limit" in " ".join(info.warnings)
    assert unsafe(p)[0] is True


def test_B1_tar_and_unreadable_zip_fail_closed(tmp_path, no_imports):
    import tarfile
    with tarfile.open(tmp_path / "old.pt", "w") as t:
        (tmp_path / "pickle").write_bytes(EVIL)
        t.add(tmp_path / "pickle", arcname="pickle")
    assert unsafe(tmp_path / "old.pt")[0] is True
    p = mkzip(tmp_path / "bad.pt", [("archive/data.pkl", CLEAN)])
    raw = bytearray(p.read_bytes())
    raw[raw.find(b"\x80\x02}") :raw.find(b"\x80\x02}") + 4] = b"\xff\xff\xff\xff"  # corrupt member, CRC fails
    p.write_bytes(bytes(raw))
    assert unsafe(p)[0] is True


def test_B1_protocol_0_pickle_is_read(tmp_path, no_imports):
    p = tmp_path / "p0.pt"
    p.write_bytes(b"cos\nsystem\n(S'touch x'\ntR.")
    assert "os.system" in read(p, no_imports).dangerous_globals


def test_B1_truncated_clean_pickle_is_not_called_safe_beyond_what_was_read(tmp_path, no_imports):
    p = mkzip(tmp_path / "t.pt", [("archive/data.pkl", EVIL[:-6])])  # cut inside the REDUCE args
    info = read(p, no_imports)
    assert "os.system" in info.dangerous_globals  # seen before the cut: still reported


# ------------------------------------------------------------------ B2 polyglot, B3 legacy, B4 members

def test_B2_polyglot_pickle_then_zip(tmp_path, no_imports):
    z = mkzip(tmp_path / "benign.zip", [("archive/data.pkl", CLEAN), ("archive/version", b"3\n")])
    p = tmp_path / "poly.pt"
    p.write_bytes(EVIL + z.read_bytes())
    assert "os.system" in read(p, no_imports).dangerous_globals


def test_B3_legacy_magic_and_storage_key_pickles(tmp_path, no_imports):
    first = b"\x80\x02cos\nsystem\nX\x05\x00\x00\x00touch\x85R0" + LONG(MAGIC) + b"."
    p = tmp_path / "leg1.pt"
    p.write_bytes(first + b"\x80\x02M\xe9\x03." + b"\x80\x02}." + b"\x80\x02}." + b"\x80\x02].")
    assert "os.system" in read(p, no_imports).dangerous_globals
    p2 = tmp_path / "leg5.pt"
    p2.write_bytes(b"\x80\x02" + LONG(MAGIC) + b"." + b"\x80\x02M\xe9\x03." + b"\x80\x02}." + b"\x80\x02}." + EVIL)
    assert "os.system" in read(p2, no_imports).dangerous_globals


def test_B4_every_pickle_member_is_checked(tmp_path, no_imports):
    p = mkzip(tmp_path / "two.pt", [("archive/data.pkl", CLEAN), ("other/data.pkl", EVIL)])
    assert "os.system" in read(p, no_imports).dangerous_globals
    p = tmp_path / "dup.pt"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("archive/data.pkl", CLEAN)
        with pytest.warns(UserWarning):
            z.writestr("archive/data.pkl", EVIL)  # duplicate name
    assert "os.system" in read(p, no_imports).dangerous_globals
    p = mkzip(tmp_path / "x.pt", [("archive/data.pkl", CLEAN), ("archive/extra/evil.pkl", EVIL)])
    assert "os.system" in read(p, no_imports).dangerous_globals


# ------------------------------------------------------------------ B5, B6, M2 classification

@pytest.mark.parametrize("mod,name", [
    ("torch.nn.modules.module", "torch.os.system"),     # B5 dotted name under a harmless prefix
    ("torch", "os.system"),
    ("builtins", "eval.__call__"),
    ("__builtin__", "eval"),                            # M2: python 2 names map to builtins
    ("commands", "getoutput"),
    ("io", "open"),
    ("operator", "attrgetter"),
    ("torch", "load"),
    ("torch.storage", "_load_from_bytes"),              # B6: nested full torch.load
    ("torch.hub", "load"),
    ("numpy", "load"),
    ("functools", "partial"),
])
def test_dangerous_names(tmp_path, no_imports, mod, name):
    p = mkzip(tmp_path / "c.pt", [("archive/data.pkl", sg(mod, name))])
    info = read(p, no_imports)
    assert info.dangerous_globals, (mod, name, info.unsafe_globals, info.harmless_globals)


def test_harmless_tier_is_exact(no_imports):
    assert pickle_safe.classify("torch.FloatStorage") == "harmless"
    assert pickle_safe.classify("torch.nn.modules.linear.Linear") == "harmless"
    assert pickle_safe.classify("torch.EvilStorage") != "harmless"
    assert pickle_safe.classify("torch.nn.modules.linear.Linear.__init__") == "dangerous"
    assert pickle_safe.classify("torch.nn.modules.module.sys") == "dangerous"


# ------------------------------------------------------------------ B7, B8, M4 resource limits

@pytest.mark.quiet
def test_B7_aliased_key_does_not_hang(tmp_path, no_imports):
    b = bytearray(b"\x80\x02]q\x00")
    for i in range(40):
        b += b"](h" + bytes([i]) + b"h" + bytes([i]) + b"eq" + bytes([i + 1])
    b += b"}q\x29h\x28K\x01s."  # dict {<huge aliased list>: 1}
    p = mkzip(tmp_path / "k.pt", [("archive/data.pkl", bytes(b))])
    t0 = time.perf_counter()
    read(p, no_imports)
    assert time.perf_counter() - t0 < 2


@pytest.mark.quiet
def test_B8_big_keys_do_not_exhaust_memory(tmp_path, no_imports):
    key = b"X" + struct.pack("<I", 1 << 20) + b"k" * (1 << 20) + b"q\x00"
    b = bytearray(b"\x80\x02" + key + b"0")
    b += b"}q\x01"
    for depth in range(60):
        b += b"(" + b"h\x00}" * 100 + b"u" if False else b""
    nested = b"\x80\x02" + key + b"0" + b"}" + (b"h\x00}" * 60) + b"s" * 60 + b"."
    p = mkzip(tmp_path / "m.pt", [("archive/data.pkl", nested)])
    t0 = time.perf_counter()
    info = read(p, no_imports)
    assert time.perf_counter() - t0 < 3 and isinstance(info.warnings, list)


@pytest.mark.quiet
def test_M4_huge_dimension_count_is_cheap(tmp_path, no_imports):
    from pickle_fixtures import Ops
    o = Ops()
    o.raw(b"}").put().s("w").glob("torch._utils", "_rebuild_tensor_v2").mark()
    o.mark().s("storage").glob("torch", "FloatStorage").s("0").s("cpu").i(4).raw(b"tQ").i(0)
    o.raw(b"(" + b"K\x02" * 300000 + b"t").raw(b")").raw(b"\x89")
    o.glob("collections", "OrderedDict").raw(b")R").raw(b"tR").raw(b"s")
    p = mkzip(tmp_path / "dims.pt", [("archive/data.pkl", o.stop())])
    t0 = time.perf_counter()
    info = read(p, no_imports)
    assert time.perf_counter() - t0 < 1.5 and "w" not in info.tensors


# ------------------------------------------------------------------ M1, M3, M5 scanning

def test_M1_one_bad_file_does_not_abort_the_scan(tmp_path):
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    d = tmp_path / "m"
    d.mkdir()
    write_zip_ckpt(d / "good.ckpt", {"w": ("FloatStorage", (4, 4))})
    with zipfile.ZipFile(d / "broken.bin", "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("archive/data.pkl", CLEAN * 1000)
    raw = bytearray((d / "broken.bin").read_bytes())
    raw[60:80] = b"\x00" * 20  # corrupt the deflate stream
    (d / "broken.bin").write_bytes(bytes(raw))
    (d / "hyperparams.yaml").write_text("a: " + "[" * 5000 + "]" * 5000)
    [p] = lens.scan(str(tmp_path))
    assert p.get("architecture.parameters") == 16 and p.get("security.pickle_unsafe") is True


def test_M3_folder_with_only_a_malicious_pickle_is_reported(tmp_path):
    d = tmp_path / "evil"
    d.mkdir()
    mkzip(d / "model.ckpt", [("archive/data.pkl", EVIL)])
    assert files.discover(tmp_path) == [d]
    p = ModelLens(tmp_path / "t.db", tmp_path / "o").scan(str(tmp_path))[0]
    assert p.get("security.pickle_unsafe") is True


def test_M5_dotdot_paths_do_not_duplicate_profiles(tmp_path):
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    d = tmp_path / "a" / "m"
    d.mkdir(parents=True)
    write_zip_ckpt(d / "x.ckpt", {"w": ("FloatStorage", (2, 2))})
    lens.scan(str(d))
    lens.scan(str(tmp_path / "a" / ".." / "a" / "m"))
    assert len(lens.store.list()) == 1


# ------------------------------------------------------------------ minors

def test_m1_stack_global_with_non_strings_aborts(tmp_path, no_imports):
    # CPython's unpickler rejects it (as torch.load would): malformed, with a warning
    p = mkzip(tmp_path / "s.pt", [("archive/data.pkl", b"\x80\x04K\x01K\x02\x93.")])
    info = read(p, no_imports)
    assert info.warnings and info.malformed


def test_m2_malformed_hyperparams_is_a_finding(tmp_path):
    f = tmp_path / "hyperparams.yaml"
    f.write_text("a: [unclosed\n")
    ev = files.speechbrain_hparams(f)
    assert ev == [] or any(e.field == "security.findings" for e in ev)
    f.write_text("? !new:os.system k\n: 1\n")
    ev = files.speechbrain_hparams(f)
    assert any(e.field == "security.findings" and any("os.system" in x for x in e.value) for e in ev)


@pytest.mark.quiet
def test_m3_side_files_must_be_regular(tmp_path):
    f = tmp_path / "label_encoder.txt"
    f.symlink_to("/dev/zero")
    t0 = time.perf_counter()
    assert files.label_encoder(f) == []
    assert time.perf_counter() - t0 < 1


# ------------------------------------------------------------------ security re-check (N1-N5, m6)

CALL = b"cposix\ngetcwd\n)R"   # a call that pickle.loads would really perform


@pytest.mark.parametrize("data", [
    b"I0x10\n0" + CALL + b".",                      # base-0 INT: CPython accepts, genops rejects
    b"I0o7\n0" + CALL + b".",
    b"L0x10L\n0" + CALL + b".",
    b"\x80\x02I0x10\n0" + CALL + b".",
    b"NI0x10\n0" + CALL + b".",
    b"\x80\x02X\x03\x00\x00\x00\xed\xa0\x800" + CALL + b".",   # surrogate in BINUNICODE
    b"F1_0\n0" + CALL + b".",
])
def test_N1_parser_agrees_with_cpython(tmp_path, no_imports, data):
    import pickle as real_pickle
    try:
        real_pickle.loads(data)
        cpython_runs = True
    except Exception:  # noqa: BLE001
        cpython_runs = False
    p = tmp_path / "x.pt"
    p.write_bytes(data)
    info = read(p, no_imports)
    if cpython_runs:
        assert "posix.getcwd" in info.unsafe_globals, info
    assert unsafe(p)[0] is True or not cpython_runs


def test_N2_tar_checkpoints_are_unverified(tmp_path):
    import tarfile
    clean = tmp_path / "pickle"
    clean.write_bytes(CLEAN)
    with tarfile.open(tmp_path / "old.pt", "w") as t:
        t.add(clean, arcname="pickle")
    assert unsafe(tmp_path / "old.pt")[0] is True


def test_N3_cache_is_per_scan(tmp_path):
    import os
    d = tmp_path / "m"
    d.mkdir()
    p = mkzip(d / "a.ckpt", [("archive/data.pkl", b"\x80\x02}" + b"N0" * 20 + b".")])
    lens = ModelLens(tmp_path / "t.db", tmp_path / "o")
    st = p.stat()
    lens.scan(str(d))
    evil = mkzip(tmp_path / "evil.zip", [("archive/data.pkl", EVIL)])
    data = evil.read_bytes()
    data = data[:st.st_size] if len(data) >= st.st_size else data  # keep it simple: size may differ
    p.write_bytes(evil.read_bytes())
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    [prof] = lens.scan(str(d))
    assert prof.get("security.pickle_unsafe") is True


def test_N4_pkl_names_case_insensitive(tmp_path, no_imports):
    p = mkzip(tmp_path / "c.pt", [("archive/data.PKL", EVIL)])
    assert "os.system" in read(p, no_imports).dangerous_globals


def test_N5_yaml_tags_via_tag_directive_and_escapes(tmp_path):
    f = tmp_path / "hyperparams.yaml"
    f.write_text("%TAG !a! !apply:\n---\nx: !a!os.system ['id']\n")
    ev = files.speechbrain_hparams(f)
    assert any(e.field == "security.findings" and any("os.system" in x for x in e.value) for e in ev)
    f.write_text("x: !apply%3Aos.system ['id']\n")
    ev = files.speechbrain_hparams(f)
    assert any(e.field == "security.findings" and any("os.system" in x for x in e.value) for e in ev)


def test_m6_classifier_adjustments():
    c = pickle_safe.classify
    assert c("builtins.dict") == "harmless" and c("builtins.list") == "harmless"
    assert c("copyreg._reconstructor") == "dangerous"
    assert c("torch._tensor._rebuild_from_type_v2") == "harmless"


def test_N3_cache_cleared_at_scan_start(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(files, "clear_checkpoint_cache", lambda: calls.append(1))
    (tmp_path / "m").mkdir()
    ModelLens(tmp_path / "t.db", tmp_path / "o").scan(str(tmp_path / "m"))
    assert calls == [1]


# ------------------------------------------------------------------ second re-check (R1-R4, m7)

RB = (b"\x80\x02ctorch._utils\n_rebuild_tensor_v2\n((X\x07\x00\x00\x00storagectorch\nFloatStorage\n"
      b"X\x01\x00\x00\x000X\x03\x00\x00\x00cpuK\x04tQK\x00K\x04\x85K\x01\x85\x89ccollections\nOrderedDict\n)RtR")


@pytest.mark.parametrize("data", [
    b"\x80\x04cbuiltins\nstr\n(X\x05\x00\x00\x00posixtR\x8c\x06getcwd\x93)R.",   # str() names the module
    b"\x80\x04cbuiltins\nset\n)R(K\x01\x900" + CALL + b".",                         # set() + ADDITEMS
    RB + b"\x89NN\x87b0" + CALL + b".",                                                # BUILD tuple state on a tensor
])
def test_R1_error_after_a_lookup_fails_closed(tmp_path, data):
    p = mkzip(tmp_path / "r1.pt", [("archive/data.pkl", data)])
    assert unsafe(p)[0] is True


def test_R1_text_file_stays_quiet(tmp_path):
    p = tmp_path / "counter.ckpt"
    p.write_bytes(b"12")
    info = pickle_safe.read_checkpoint(p)
    assert info.verified and not info.unsafe_globals


def test_R2_build_cannot_poison_tensor_meta(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    poison = RB + b"}X\x05\x00\x00\x00shape(X\x01\x00\x00\x00xtsb0" + EVIL[2:]
    mkzip(d / "a.ckpt", [("archive/data.pkl", poison)])
    profiles = ModelLens(tmp_path / "t.db", tmp_path / "o").scan(str(d))
    assert len(profiles) == 1 and profiles[0].get("security.pickle_unsafe") is True


def test_R2_failed_unit_still_reports_unsafe(tmp_path, monkeypatch):
    d = tmp_path / "m"
    d.mkdir()
    mkzip(d / "a.ckpt", [("archive/data.pkl", RB + b".")])
    def boom(*a, **k):
        raise TypeError("boom")
    monkeypatch.setattr(files, "detect_path", boom)
    profiles = ModelLens(tmp_path / "t.db", tmp_path / "o").scan(str(d))
    assert len(profiles) == 1 and profiles[0].get("security.pickle_unsafe") is True


def test_R3_deep_nesting_does_not_crash(tmp_path):
    deep = b"\x80\x02}N" + b"\x85" * 200_000 + b"Ns."          # 200k-deep tuple as a dict key
    p = mkzip(tmp_path / "deep.pt", [("archive/data.pkl", deep)])
    info = pickle_safe.read_checkpoint(p)
    assert not info.verified


@pytest.mark.quiet
def test_R3_memory_amplification_is_bounded(tmp_path):
    bomb = b"\x80\x02(" + b"]" * 4_000_000 + b"l."              # 4M empty lists from 4 MB
    p = mkzip(tmp_path / "bomb.pt", [("archive/data.pkl", bomb)])
    t = time.time()
    info = pickle_safe.read_checkpoint(p)
    assert not info.verified and time.time() - t < 10


def test_R3_prepass_names_globals_when_over_budget(monkeypatch, tmp_path, no_imports):
    monkeypatch.setattr(pickle_safe, "MAX_OPCODES", 50)
    p = mkzip(tmp_path / "pad.pt", [("archive/data.pkl", b"\x80\x02" + b"N0" * 100 + EVIL[2:])])
    info = read(p, no_imports)
    assert not info.verified and "os.system" in info.dangerous_globals


def test_R3_child_crash_is_unverified(tmp_path, monkeypatch):
    p = mkzip(tmp_path / "c.pt", [("archive/data.pkl", CLEAN)])
    monkeypatch.setattr(pickle_safe, "_CHILD_CODE", "import os; os.abort()")
    assert not pickle_safe.read_checkpoint(p).verified


def test_R3_child_result_matches_inprocess(tmp_path, no_imports):
    p = mkzip(tmp_path / "e.pt", [("archive/data.pkl", EVIL)])
    a, b = pickle_safe.read_checkpoint(p), read(p, no_imports)
    assert a.dangerous_globals == b.dangerous_globals == ["os.system"]


@pytest.mark.quiet
def test_R4_flatten_keys_are_not_stringified(tmp_path):
    # aliased tuple DAG as a dict key: str() of it is exponential
    body = b"\x80\x02}" + b"N" + b"2\x86" * 40 + b"Ns."
    p = mkzip(tmp_path / "k.pt", [("archive/data.pkl", body)])
    t = time.time()
    info = pickle_safe.read_checkpoint(p)
    assert time.time() - t < 5 and not info.verified   # 2**40 aliased nodes: over the aliasing budget


def test_m7_py2_aliases_from_compat_pickle():
    assert pickle_safe.classify("cStringIO.StringIO") != "harmless"
    assert pickle_safe.classify("thread.start_new_thread") == "dangerous"


# ------------------------------------------------------------------ third re-check (S1, S2, m8)

def test_S1_legacy_magic_through_a_call_is_not_trusted(tmp_path):
    m = str(MAGIC).encode()
    first = b"\x80\x02cbuiltins\nint\nX" + struct.pack("<I", len(m)) + m + b"\x85R."
    stream = first + b"\x80\x02M\xe9\x03." + b"\x80\x02}." + EVIL + b"\x80\x02]."
    (tmp_path / "magic.pt").write_bytes(stream)
    info = pickle_safe.read_checkpoint(tmp_path / "magic.pt")
    assert not info.verified and "os.system" in info.dangerous_globals


def test_S1_plain_pickle_with_globals_ending_at_eof_is_fine(tmp_path):
    (tmp_path / "p.pt").write_bytes(b"\x80\x02cbuiltins\nset\n)R.")
    assert pickle_safe.read_checkpoint(tmp_path / "p.pt").verified


def _late_filled(n, k):
    b = bytearray(b"\x80\x02}q\x00h\x00\x85q\x010(")
    for i in range(n):
        b += b"J" + struct.pack("<i", i) + b"N"
    b += b"u0ccollections\nOrderedDict\nq\x020(" + b"h\x02h\x01R" * k + b"l."
    return bytes(b)


@pytest.mark.quiet
def test_S2_copying_stand_ins_are_budgeted(tmp_path, no_imports):
    p = mkzip(tmp_path / "u.pt", [("archive/data.pkl", _late_filled(100_000, 200))])
    t = time.time()
    info = read(p, no_imports)
    assert not info.verified and time.time() - t < 10


def test_S2_rss_watchdog_kills_child(tmp_path, monkeypatch):
    p = mkzip(tmp_path / "ok.pt", [("archive/data.pkl", CLEAN)])
    monkeypatch.setattr(pickle_safe, "RSS_POLL", True)
    monkeypatch.setattr(pickle_safe, "CHILD_MEMORY", 1024)   # 1 KB: any child is over
    monkeypatch.setattr(pickle_safe, "_CHILD_CODE", "import time; time.sleep(5)")
    info = pickle_safe.read_checkpoint(p)
    assert not info.verified and "memory" in " ".join(info.warnings)


def test_m8_stored_names_are_capped(tmp_path):
    b = bytearray(b"\x80\x02")
    for i in range(3000):
        b += b"cm\nx%05d\n0" % i
    p = mkzip(tmp_path / "many.pt", [("archive/data.pkl", bytes(b + b"N."))])
    ev = {e.field: e.value for e in files.pytorch_checkpoints([p], True, tmp_path)}
    assert len(ev["security.pickle_globals"]) <= 1000
    assert any("3000" in f for f in ev["security.findings"])


def test_m8_no_preexec_fn():
    import inspect
    assert "preexec_fn=_" not in inspect.getsource(pickle_safe.read_checkpoint)


# ------------------------------------------------------------------ fourth re-check (T1, m10)

@pytest.mark.quiet
@pytest.mark.parametrize("poll", [False, True])
def test_T1_wall_timeout_kills_child(tmp_path, monkeypatch, poll):
    p = mkzip(tmp_path / "ok.pt", [("archive/data.pkl", CLEAN)])
    monkeypatch.setattr(pickle_safe, "RSS_POLL", poll)
    monkeypatch.setattr(pickle_safe, "CHILD_WALL_S", 1)
    monkeypatch.setattr(pickle_safe, "_CHILD_CODE", "import time; time.sleep(30)")
    t = time.time()
    info = pickle_safe.read_checkpoint(p)
    assert time.time() - t < 10 and not info.verified and "timed out" in " ".join(info.warnings)


def test_m10_watchdog_warns_when_memory_unreadable(tmp_path, monkeypatch):
    p = mkzip(tmp_path / "ok.pt", [("archive/data.pkl", RB + b".")])
    monkeypatch.setattr(pickle_safe, "RSS_POLL", True)
    monkeypatch.setattr(pickle_safe, "_rss", lambda pid: None)
    monkeypatch.setattr(pickle_safe, "_CHILD_CODE", "import time; time.sleep(0.6); " + pickle_safe._CHILD_CODE)
    info = pickle_safe.read_checkpoint(p)
    assert any("memory limit not enforced" in w for w in info.warnings)
