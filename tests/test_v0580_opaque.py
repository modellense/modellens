# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.58.0: opaque model inventory in `mll scan` (plan with its review revisions 1-16).

Every fixture is made up here (random bytes, fake headers); no real application file is read."""
from __future__ import annotations

import hashlib
import json
import os
import random
import stat
import struct

import pytest

from modellens import plugin_api, refine
from modellens.detectors import files, opaque
from modellens.service import ModelLens


def rb(seed: int, n: int) -> bytes:
    return random.Random(seed).randbytes(n)


def low(n: int, seed: int = 0) -> bytes:
    """low-entropy bytes: a small alphabet, repeated"""
    r = random.Random(seed)
    return bytes(r.choice(b"abcd\x00\x01") for _ in range(n))


def bytenn(version: int, n: int, seed: int) -> bytes:
    return b"BM\x00" + bytes([version]) + rb(seed, n - 4)


def sentencepiece(n_pieces: int = 40) -> bytes:
    """a minimal SentencePiece ModelProto: repeated field 1 (pieces) = {1: piece string, 2: float score}"""
    out = b""
    for i in range(n_pieces):
        piece = f"▁tok{i}".encode()
        inner = b"\x0a" + bytes([len(piece)]) + piece + b"\x15" + struct.pack("<f", -float(i))
        out += b"\x0a" + bytes([len(inner)]) + inner
    return out


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    return ModelLens(db_path=str(tmp_path / "t.db"))


def opaque_profiles(profiles):
    return [p for p in profiles if p.get("file.opaque")]


def tree(root, n_model=69, n_high=20, n_bytenn=8, size=20 * 1024):
    d = root / "models"
    d.mkdir(parents=True)
    for i in range(n_model):
        data = rb(1000 + i, size) if i < n_high else low(size, i)
        (d / f"m{i:02d}.model").write_bytes(data)
    for i in range(n_bytenn):
        (d / f"b{i}.bytenn").write_bytes(bytenn(3 if i < n_bytenn // 2 else 4, size, 2000 + i))
    return d


# ---------------------------------------------------------------- AT1: the reported shape

def test_at1_inventory_counts_labels_sizes_hashes(lens, tmp_path):
    d = tree(tmp_path)
    got = opaque_profiles(lens.scan(str(d)))
    assert len(got) == 77
    by = {os.path.basename(p.target.location): p for p in got}
    for name, p in by.items():
        data = (d / name).read_bytes()
        assert p.get("file.size_bytes") == len(data)
        assert p.get("file.sha256") == hashlib.sha256(data).hexdigest()
    labels = [p.get("architecture.format") for p in got]
    assert labels.count("ByteNN v3") == 4 and labels.count("ByteNN v4") == 4
    assert labels.count("unreadable: high entropy (encrypted or compressed)") == 20
    assert labels.count("unrecognised .model file") == 49
    assert sum(p.get("file.entropy") == "high" for p in got) == 20 + 8    # the ByteNN tails are random too
    assert all(p.target.kind == "file" for p in got)


def test_review1_no_vendor_from_the_extension(lens, tmp_path):
    d = tmp_path / "x"
    d.mkdir()
    (d / "w2v.model").write_bytes(b"\x80\x04\x95" + low(20000))        # gensim-like pickle header
    (d / "xgb.model").write_bytes(b"binf" + low(20000, 3))             # XGBoost-like binary
    for p in opaque_profiles(lens.scan(str(d))):
        assert "bytedance" not in json.dumps({k: v.value for k, v in p.fields.items()}).lower()
        assert p.get("architecture.format") == "unrecognised .model file"


def test_review9_file_root_and_upper_case_suffix(lens, tmp_path):
    f = tmp_path / "ONE.BYTENN"
    f.write_bytes(bytenn(4, 20000, 7))
    got = opaque_profiles(lens.scan(str(f)))
    assert len(got) == 1 and got[0].get("architecture.format") == "ByteNN v4"


def test_bytenn_other_version_byte(tmp_path):
    f = tmp_path / "z.bytenn"
    f.write_bytes(bytenn(9, 20000, 8))
    ev = opaque.read_unit(f)
    assert {e.field: e.value for e in ev}["architecture.format"] == "ByteNN (header version 9)"


# ---------------------------------------------------------------- AT2/AT3/review 13: false positives

def test_at2_control_hf_tree_and_tokenizers_unchanged(lens, tmp_path):
    hf = tmp_path / "hf"
    hf.mkdir()
    (hf / "config.json").write_text(json.dumps({"model_type": "llama", "architectures": ["LlamaForCausalLM"]}))
    hdr = json.dumps({"w": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]}}).encode()
    (hf / "model.safetensors").write_bytes(struct.pack("<Q", len(hdr)) + hdr + b"\x00" * 8)
    (hf / "tokenizer.model").write_bytes(sentencepiece())
    (hf / "sub").mkdir()
    (hf / "sub" / "extra.model").write_bytes(rb(5, 20000))      # descendant of a found unit (review 9)
    lone = tmp_path / "lone"
    lone.mkdir()
    (lone / "spiece.model").write_bytes(rb(6, 20000))
    llama = tmp_path / "llama"
    llama.mkdir()
    (llama / "tokenizer.model").write_bytes(sentencepiece())
    before = [str(u) for u in files.discover(tmp_path, opaque=False)]
    after = [str(u) for u in files.discover(tmp_path)]
    assert after == before == [str(hf)]
    assert opaque_profiles(lens.scan(str(tmp_path))) == []


def test_at3_sentencepiece_guard_needs_the_float_score(tmp_path):
    d = tmp_path / "sp"
    d.mkdir()
    (d / "vocab.model").write_bytes(sentencepiece())
    assert opaque.is_tokenizer_file(d / "vocab.model")
    # a protobuf that only starts like one (field 1 LEN, nested string) but has no float score: kept (review 8)
    fake = b"\x0a\x08\x0a\x06abcdef" + low(20000)
    (d / "container.model").write_bytes(fake)
    assert not opaque.is_tokenizer_file(d / "container.model")
    units = [u.name for u in files.discover(d)]
    assert units == ["container.model"]


def test_review13_training_state_pickles_beside_model_files(lens, tmp_path):
    d = tmp_path / "mix"
    d.mkdir()
    (d / "optimizer.bin").write_bytes(b"\x80\x02}q\x00.")      # not reported today
    (d / "a.model").write_bytes(low(20000))
    names = [os.path.basename(p.target.location) for p in lens.scan(str(d))]
    assert names == ["a.model"]


def test_no_opaque_switch(lens, tmp_path):
    d = tree(tmp_path, n_model=3, n_high=1, n_bytenn=2)
    assert opaque_profiles(lens.scan(str(d), opaque=False)) == []


# ---------------------------------------------------------------- review 2: entropy

@pytest.mark.parametrize("size,expect", [(4 * 1024, "unknown"), (16 * 1024, "high"), (64 * 1024, "high")])
def test_review2_entropy_class_on_random_bytes(size, expect):
    for seed in range(20):
        assert opaque.entropy_class(rb(seed, size)) == expect, (size, seed)


def test_review2_entropy_low_and_text():
    assert opaque.entropy_class(low(64 * 1024)) == "not high"
    assert opaque.entropy_class(b"hello world " * 6000) == "not high"
    assert opaque.entropy_class(b"") == "unknown"


def test_review2_only_the_head_is_read(tmp_path, monkeypatch):
    f = tmp_path / "big.model"
    f.write_bytes(low(70 * 1024) + rb(1, 1024 * 1024))     # random tail beyond the 64 KiB head
    ev = {e.field: e.value for e in opaque.read_unit(f)}
    assert ev["file.entropy"] == "not high"


# ---------------------------------------------------------------- AT4: manifest

def write(path, obj):
    path.write_text(json.dumps(obj))


def test_at4_manifest_names_the_file(lens, tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "face.model").write_bytes(low(20000))
    (d / "other.model").write_bytes(low(20000, 2))
    write(d / "model_meta.json", {"models": [{"file": "face.model", "model_name": "FaceThing", "name": "ignored"},
                                             {"path": "nothere.model", "name": "Nope"}]})
    by = {os.path.basename(p.target.location): p for p in lens.scan(str(d))}
    face = by["face.model"]
    ev = [e for e in face.evidence if e.field == "identity.name" and e.source == "opaque:manifest"]
    assert ev and ev[0].value == "FaceThing" and ev[0].confidence == 0.5
    assert not [e for e in by["other.model"].evidence if e.source == "opaque:manifest"]


def test_review15_first_match_wins_and_stem_matches(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "seg.model").write_bytes(low(20000))
    write(d / "model_meta.json", [{"id": "seg", "name": "First"}, {"id": "seg.model", "name": "Second"}])
    names = [e.value for e in opaque.read_unit(d / "seg.model") if e.source == "opaque:manifest"]
    assert names == ["First"]


@pytest.mark.parametrize("payload", [
    "x" * (2 * 1024 * 1024),                           # over 1 MiB
    "[" * 10000 + "]" * 10000,                          # nesting
    '{"a": NaN, "file": "n.model", "name": "x"}',       # NaN refused
    '"just a string"',                                  # non-object root
])
def test_at4_hostile_manifests_give_no_name(tmp_path, payload):
    d = tmp_path / "h"
    d.mkdir()
    (d / "n.model").write_bytes(low(20000))
    (d / "model_meta.json").write_text(payload)
    ev = opaque.read_unit(d / "n.model")
    assert not [e for e in ev if e.source == "opaque:manifest"]
    assert {e.field for e in ev} >= {"file.sha256", "file.size_bytes"}


def test_at4_manifest_values_are_cleaned(tmp_path):
    d = tmp_path / "c"
    d.mkdir()
    (d / "n.model").write_bytes(low(20000))
    secret = "sk-ant-api03-" + "A" * 90
    write(d / "model_meta.json", [{"file": "n.model", "name": "bad\x1b[31m " + secret + " " + "y" * 300}])
    (v,) = [e.value for e in opaque.read_unit(d / "n.model") if e.source == "opaque:manifest"]
    assert "\x1b" not in v and secret not in v and len(v) <= 120


def test_at4_manifest_symlink_to_device_is_ignored(tmp_path):
    d = tmp_path / "s"
    d.mkdir()
    (d / "n.model").write_bytes(low(20000))
    os.symlink("/dev/zero", d / "model_meta.json")
    assert not [e for e in opaque.read_unit(d / "n.model") if e.source == "opaque:manifest"]


# ---------------------------------------------------------------- AT5 / review 10: hostile units

def test_at5_hostile_units_never_abort_a_scan(lens, tmp_path):
    d = tmp_path / "bad"
    d.mkdir()
    (d / "empty.model").write_bytes(b"")
    os.mkfifo(d / "pipe.model")
    locked = d / "locked.model"
    locked.write_bytes(low(20000))
    locked.chmod(0)
    (d / "dirlink.model").symlink_to(tmp_path)
    (d / "fine.bytenn").write_bytes(bytenn(4, 20000, 1))
    try:
        got = {os.path.basename(p.target.location): p for p in lens.scan(str(d))}
    finally:
        locked.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert "fine.bytenn" in got and "pipe.model" not in got and "dirlink.model" not in got
    assert got["empty.model"].get("file.size_bytes") == 0
    assert got["empty.model"].get("file.entropy") == "unknown"
    if os.geteuid() != 0:
        assert "locked.model" not in got
        assert any("locked.model" in e for e in lens.last_scan_errors)


def test_review10_file_changed_while_reading(tmp_path, monkeypatch):
    f = tmp_path / "grow.model"
    f.write_bytes(low(40000))
    real = opaque._chunks

    def growing(fd, size):
        for i, c in enumerate(real(fd, size)):
            if i == 0:
                with open(f, "ab") as g:
                    g.write(b"more")
            yield c
    monkeypatch.setattr(opaque, "_chunks", growing)
    with pytest.raises(opaque.OpaqueError, match="changed while reading"):
        opaque.read_unit(f)


# ---------------------------------------------------------------- AT6 / review 3: rescans

def test_at6_rescan_of_unchanged_files_writes_nothing(lens, tmp_path):
    d = tree(tmp_path, n_model=3, n_high=1, n_bytenn=2)
    first = {p.id: p.updated_at for p in lens.scan(str(d))}
    hist = {pid: len(lens.store.history(pid)) for pid in first}
    second = {p.id: p.updated_at for p in lens.scan(str(d))}
    assert second == first
    assert {pid: len(lens.store.history(pid)) for pid in first} == hist
    target = d / "m02.model"
    target.write_bytes(target.read_bytes()[:-1] + b"Z")
    third = {os.path.basename(p.target.location): p for p in lens.scan(str(d))}
    changed = third["m02.model"]
    assert changed.get("file.sha256") == hashlib.sha256(target.read_bytes()).hexdigest()
    assert len(lens.store.history(changed.id)) == hist[changed.id] + 1


def test_review_w1_manifest_name_with_family_rescans_without_writing(lens, tmp_path):
    """Work review finding 1: a manifest name that derives family/size/vendor must not make every rescan write."""
    d = tmp_path / "m"
    d.mkdir()
    (d / "face.model").write_bytes(low(20000))
    write(d / "model_meta.json", {"models": [{"file": "face.model", "model_name": "Llama Face 3B"}]})
    (p,) = lens.scan(str(d))
    assert any(e.source.startswith("derived:") for e in p.evidence)
    n = len(lens.store.history(p.id))
    for _ in range(2):
        (q,) = lens.scan(str(d))
        assert q.updated_at == p.updated_at
    assert len(lens.store.history(p.id)) == n


@pytest.mark.quiet
def test_review_w2_large_flat_manifest_is_linear(tmp_path):
    """Work review finding 2: a 1 MiB manifest holding one flat array is read in well under 2 s."""
    import time
    d = tmp_path / "m"
    d.mkdir()
    (d / "x.model").write_bytes(low(20000))
    (d / "model_meta.json").write_text("[" + ",".join(["0"] * 500000) + "]")
    assert (d / "model_meta.json").stat().st_size <= opaque.MANIFEST_MAX
    t = time.perf_counter()
    opaque.read_unit(d / "x.model")
    assert time.perf_counter() - t < 2.0


# ---------------------------------------------------------------- AT7 / O5: corrections refused, inspect refused

def test_at7_measured_only_fields(lens, tmp_path):
    for f in ("file.size_bytes", "file.sha256", "file.entropy", "file.opaque"):
        assert f in refine.MEASURED_ONLY
    assert "opaque" in refine.CORE_SOURCE_PREFIXES
    d = tree(tmp_path, n_model=1, n_high=0, n_bytenn=0)
    (p,) = lens.scan(str(d))
    with pytest.raises(ValueError):
        lens.correct(p.id, corrections={"file.sha256": "0" * 64})
    with pytest.raises(ValueError):
        lens.correct(p.id, unset=["file.opaque"])


def test_at7_inspect_and_diff_refuse_opaque(lens, tmp_path):
    d = tree(tmp_path, n_model=2, n_high=0, n_bytenn=0)
    a, b = lens.scan(str(d))
    with pytest.raises(ValueError, match="cannot be read \\(opaque\\)"):
        lens.inspect_profile(a.id)
    with pytest.raises(ValueError, match="cannot be read \\(opaque\\)"):
        lens.diff(a.id, b.id)


# ---------------------------------------------------------------- review 4: the plugin_api helper

def test_review4_opaque_row_is_pure(lens, tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    (d / "a.bytenn").write_bytes(bytenn(3, 20000, 1))
    write(d / "model_meta.json", [{"file": "a.bytenn", "name": "Alpha"}])
    (p,) = lens.scan(str(d))
    row = plugin_api.opaque_row(p)
    assert row["format"] == "ByteNN v3" and row["entropy"] == "high" and row["name"] == "Alpha"
    assert row["name_from_manifest"] is True and row["size_bytes"] == 20000 and len(row["sha256"]) == 64
    assert row["folder"] == str(d) and row["id"] == p.id
    assert plugin_api.opaque_row(object()) is None


def test_review4_opaque_row_none_for_other_profiles(lens, tmp_path):
    hf = tmp_path / "hf"
    hf.mkdir()
    (hf / "config.json").write_text(json.dumps({"model_type": "llama"}))
    (p,) = lens.scan(str(hf))
    assert plugin_api.opaque_row(p) is None


# ---------------------------------------------------------------- AT9: bounded work

def test_at9_hash_reads_in_chunks(tmp_path):
    f = tmp_path / "sparse.model"
    with open(f, "wb") as g:
        g.truncate(3 * 1024 ** 3)
    seen = []
    real = opaque._chunks

    def spy(fd, size):
        for c in real(fd, size):
            seen.append(len(c))
            if len(seen) > 4:
                return
            yield c
    import modellens.detectors.opaque as mod
    mod_chunks = mod._chunks
    try:
        mod._chunks = spy
        with pytest.raises(opaque.OpaqueError):
            opaque.read_unit(f)                     # stopped early: fewer bytes than st_size
    finally:
        mod._chunks = mod_chunks
    assert seen and max(seen) <= opaque.CHUNK


def test_hash_max_gives_a_note_not_a_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(opaque, "HASH_MAX", 1000)
    f = tmp_path / "h.model"
    f.write_bytes(low(20000))
    ev = opaque.read_unit(f)
    assert not [e for e in ev if e.field == "file.sha256"]
    assert any("too large to hash" in (e.note or "") for e in ev)


# ---------------------------------------------------------------- AT8 / O6: CLI output

def cli_run(tmp_path, *args):
    from click.testing import CliRunner
    from modellens import cli
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "cli.db"), *args])


def test_at8_scan_summary_and_show_file_line(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    d = tree(tmp_path, n_model=2, n_high=1, n_bytenn=1)
    (d / "tokenizer.model").write_bytes(sentencepiece())
    r = cli_run(tmp_path, "scan", str(d))
    assert r.exit_code == 0, r.output
    assert "3 model(s) found (3 opaque, 1 skipped as tokenizer files)" in r.output
    assert "unreadable by mll: no weights, layers or parameters can be read" in r.output
    lens = ModelLens(db_path=str(tmp_path / "cli.db"))
    (p,) = [lens.store.get(r["id"]) for r in lens.store.list() if str(r.get("location", "")).endswith("b0.bytenn")]
    out = cli_run(tmp_path, "show", p.id).output
    sha = p.get("file.sha256")
    assert f"  file: 20.0 KiB · sha256 {sha[:4]}…{sha[-4:]} · ByteNN v4 · entropy high (first 64 KiB)" in out
    for k in ("size_bytes", "sha256", "entropy", "opaque"):         # review 11: not repeated in the table
        assert f"    {k} " not in out
    js = json.loads(cli_run(tmp_path, "show", p.id, "--format", "json").output)
    assert js["fields"]["file.sha256"]["value"] == sha


def test_at8_no_opaque_flag_and_refine_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    d = tree(tmp_path, n_model=1, n_high=0, n_bytenn=0)
    r = cli_run(tmp_path, "scan", str(d), "--no-opaque")
    assert r.exit_code == 0 and "0 model(s) found" in r.output
    cli_run(tmp_path, "scan", str(d))
    lens = ModelLens(db_path=str(tmp_path / "cli.db"))
    (p,) = [lens.store.get(r["id"]) for r in lens.store.list()]
    r = cli_run(tmp_path, "refine", p.id, "--set", "file.sha256=" + "0" * 64)
    assert r.exit_code == 2
    r = cli_run(tmp_path, "inspect", p.id)
    assert r.exit_code == 1 and "cannot be read (opaque)" in r.output
