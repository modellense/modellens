# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.6.0: PyTorch-checkpoint models, safe pickle reading, speech families.
Acceptance tests from plan v0.6.0 (incl. revisions)."""
import json
import sys
import time
import zipfile
from pathlib import Path

import pytest

from modellens import schemas
from modellens.detectors import files, pickle_safe
from modellens.service import ModelLens
from pickle_fixtures import (Ops, malicious_pickle, state_dict_pickle, write_legacy_ckpt, write_zip_ckpt,
                             zip_with_pickle)

TENSORS = {
    "blocks.0.conv.weight": ("FloatStorage", (64, 80, 5)),
    "blocks.0.norm.weight": ("FloatStorage", (64,)),
    "fc.weight": ("HalfStorage", (192, 64)),
    "fc.bias": ("BFloat16Storage", (192,)),
    "step": ("LongStorage", ()),
}
PARAMS = 64 * 80 * 5 + 64 + 192 * 64 + 192 + 1


@pytest.fixture
def lens(tmp_path):
    return ModelLens(tmp_path / "t.db", tmp_path / "out")


# ------------------------------------------------------------------ reader: formats (AT 2, 3, rev 6)

def test_zip_checkpoint_metadata(tmp_path):
    info = pickle_safe.read_checkpoint(write_zip_ckpt(tmp_path / "m.ckpt", TENSORS))
    assert info.format == "pytorch zip"
    assert {n: (t.dtype, t.shape) for n, t in info.tensors.items()} == {
        "blocks.0.conv.weight": ("F32", (64, 80, 5)), "blocks.0.norm.weight": ("F32", (64,)),
        "fc.weight": ("F16", (192, 64)), "fc.bias": ("BF16", (192,)), "step": ("I64", ())}
    assert info.parameters == PARAMS and info.unsafe_globals == [] and not info.warnings


def test_nested_state_dict_and_seven_arg_rebuild(tmp_path):
    info = pickle_safe.read_checkpoint(write_zip_ckpt(tmp_path / "m.pt", TENSORS, nested_under="state_dict", seven=True))
    assert "state_dict.fc.weight" in info.tensors and info.parameters == PARAMS


def test_legacy_torch_save_stream(tmp_path):
    info = pickle_safe.read_checkpoint(write_legacy_ckpt(tmp_path / "m.bin", TENSORS))
    assert info.format == "pytorch legacy"
    assert info.tensors["fc.weight"].shape == (192, 64) and info.parameters == PARAMS


# ------------------------------------------------------------------ reader: security (AT 4, rev 1, 2)

@pytest.mark.parametrize("kind,expect", [
    ("os_system", "os.system"), ("exec", "builtins.exec"), ("inst", "os.system"),
    ("obj", "subprocess.Popen"), ("newobj", "subprocess.Popen"), ("build", "os.system"),
    ("stack_global", "posix.system"), ("ext", "ext:7"),
])
def test_malicious_pickles_are_reported_and_never_executed(tmp_path, kind, expect):
    sentinel = tmp_path / "PWNED"
    before = set(sys.modules)
    info = pickle_safe.read_checkpoint(zip_with_pickle(tmp_path / f"{kind}.ckpt", malicious_pickle(kind, sentinel)))
    assert not sentinel.exists()
    assert set(sys.modules) == before
    assert expect in info.unsafe_globals
    if expect != "ext:7":
        assert expect in info.dangerous_globals


def test_harmless_globals_are_not_flagged(tmp_path):
    o = Ops()
    o.raw(b"}").put().mark().s("dev").glob("torch", "device").mark().s("cpu").raw(b"tR")
    o.s("ns").glob("argparse", "Namespace").raw(b")R").raw(b"u")
    info = pickle_safe.read_checkpoint(zip_with_pickle(tmp_path / "h.ckpt", o.stop()))
    assert info.unsafe_globals == [] and "torch.device" in info.harmless_globals


def test_abort_still_reports_globals_seen(tmp_path):
    data = malicious_pickle("os_system", tmp_path / "x")[:-3] + b"\xff\xff"  # corrupt the tail
    info = pickle_safe.read_checkpoint(zip_with_pickle(tmp_path / "bad.ckpt", data))
    assert "os.system" in info.dangerous_globals and info.warnings


# ------------------------------------------------------------------ reader: adversarial inputs (AT 5, rev 4, 5)

def _timed(fn):
    t0 = time.perf_counter()
    out = fn()
    assert time.perf_counter() - t0 < 2.0
    return out


@pytest.mark.quiet
def test_adversarial_files_warn_without_crashing(tmp_path):
    cases = {}
    (tmp_path / "empty.ckpt").write_bytes(b"")
    cases["empty"] = tmp_path / "empty.ckpt"
    (tmp_path / "notpickle.bin").write_bytes(b"GGUF\x00\x00garbage")
    cases["not a pickle"] = tmp_path / "notpickle.bin"
    with zipfile.ZipFile(tmp_path / "nodata.pt", "w") as z:
        z.writestr("archive/version", "3")
    cases["no data.pkl"] = tmp_path / "nodata.pt"
    good, _ = state_dict_pickle(TENSORS)
    cases["truncated"] = zip_with_pickle(tmp_path / "trunc.ckpt", good[: len(good) // 2])
    cases["unknown opcode"] = zip_with_pickle(tmp_path / "op.ckpt", b"\x80\x02\xfe.")
    deep = b"\x80\x02" + b"]" * 50000 + b"a" * 49999 + b"."  # 50k nested lists
    cases["deep"] = zip_with_pickle(tmp_path / "deep.ckpt", deep)
    for label, path in cases.items():
        info = _timed(lambda: pickle_safe.read_checkpoint(path))
        assert info.warnings, label
        assert not info.tensors or label == "truncated", label


@pytest.mark.quiet
def test_memo_alias_bomb_is_bounded(tmp_path):
    # each level is a list holding the previous level 10 times by reference: 10^20 leaves if expanded
    o = Ops()
    o.raw(b"]").raw(b"q\x00")
    for i in range(20):
        o.raw(b"]").raw(b"(" + b"h" + bytes([i]) + (b"h" + bytes([i])) * 9 + b"e").raw(b"q" + bytes([i + 1]))
    info = _timed(lambda: pickle_safe.read_checkpoint(zip_with_pickle(tmp_path / "bomb.ckpt", o.stop())))
    assert any("budget" in w for w in info.warnings) or info.tensors == {}


def test_limits_are_enforced(tmp_path, monkeypatch):
    # opcode limit removed by CON decision (re-check N1): CPython's unpickler does the parsing
    monkeypatch.setattr(pickle_safe, "MAX_PICKLE_BYTES", 100)
    info = pickle_safe.read_checkpoint_here(write_zip_ckpt(tmp_path / "m2.ckpt", TENSORS))
    assert any("size limit" in w for w in info.warnings)


def test_bad_shapes_are_rejected(tmp_path):
    o = Ops()
    o.raw(b"}").put().s("w")
    o.glob("torch._utils", "_rebuild_tensor_v2").mark()
    o.mark().s("storage").glob("torch", "FloatStorage").s("0").s("cpu").i(4).raw(b"tQ")
    o.i(0).tup([lambda: o.raw(b"J" + (-5).to_bytes(4, "little", signed=True))]).tup([lambda: o.i(1)])
    o.raw(b"\x89").glob("collections", "OrderedDict").raw(b")R").raw(b"tR").raw(b"s")
    info = pickle_safe.read_checkpoint(zip_with_pickle(tmp_path / "neg.ckpt", o.stop()))
    assert "w" not in info.tensors and any("shape" in w for w in info.warnings)


def test_tar_and_torchscript(tmp_path):
    import tarfile
    with tarfile.open(tmp_path / "old.pt", "w") as t:
        p = tmp_path / "x.txt"
        p.write_text("x")
        t.add(p, arcname="sys_info")
    assert "tar" in pickle_safe.read_checkpoint(tmp_path / "old.pt").format
    data, _ = state_dict_pickle({"w": ("FloatStorage", (2, 2))})
    with zipfile.ZipFile(tmp_path / "script.pt", "w") as z:
        z.writestr("model/data.pkl", data)
        z.writestr("model/code/__torch__/m.py", "def forward(self): ...")
        z.writestr("model/constants.pkl", b"\x80\x02).")
    assert pickle_safe.read_checkpoint(tmp_path / "script.pt").format == "torchscript"


# ------------------------------------------------------------------ discovery (AT 1, 9, rev 8, 9)

def speechbrain_folder(root: Path) -> Path:
    d = root / "models--speechbrain--spkrec-ecapa-voxceleb" / "snapshots" / "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286"
    d.mkdir(parents=True)
    write_zip_ckpt(d / "embedding_model.ckpt", {
        "blocks.0.conv.conv.weight": ("FloatStorage", (1024, 80, 5)),
        "blocks.1.res2net_block.blocks.0.conv.conv.weight": ("FloatStorage", (128, 128, 3)),
        "mfa.conv.conv.weight": ("FloatStorage", (3072, 3072, 1)),
        "asp.tdnn.conv.conv.weight": ("FloatStorage", (128, 9216, 1)),
        "fc.conv.weight": ("FloatStorage", (192, 6144, 1))})
    write_zip_ckpt(d / "classifier.ckpt", {"weight": ("FloatStorage", (7205, 192))})
    write_zip_ckpt(d / "mean_var_norm_emb.ckpt", {"count": ("LongStorage", ())})
    (d / "counter.ckpt").write_text("3")
    (d / "hyperparams.yaml").write_text(HPARAMS)
    (d / "label_encoder.txt").write_text("".join(f"'id{i:05d}' => {i}\n" for i in range(7205)) +
                                         "================\n'starting_index' => 0\n")
    return d


HPARAMS = """
pretrained_path: speechbrain/spkrec-ecapa-voxceleb
sample_rate: 16000
n_mels: 80
compute_features: !new:speechbrain.lobes.features.Fbank
    n_mels: !ref <n_mels>
embedding_model: !new:speechbrain.lobes.models.ECAPA_TDNN.ECAPA_TDNN
    input_size: !ref <n_mels>
    channels: [1024, 1024, 1024, 1024, 3072]
    lin_neurons: 192
classifier: !new:speechbrain.lobes.models.ECAPA_TDNN.Classifier
    input_size: 192
    out_neurons: 7205
pretrainer: !new:speechbrain.utils.parameter_transfer.Pretrainer
    loadables:
        embedding_model: !ref <embedding_model>
    paths:
        embedding_model: !ref <pretrained_path>/embedding_model.ckpt
"""


def test_checkpoint_folder_is_one_model_end_to_end(tmp_path, lens):
    d = speechbrain_folder(tmp_path / "hub")
    [p] = lens.scan(str(tmp_path / "hub"))
    assert p.get("identity.family") == "speechbrain" and p.get("identity.vendor") == "SpeechBrain"
    assert p.get("identity.name") == "speechbrain/spkrec-ecapa-voxceleb"
    assert p.get("identity.publisher") == "speechbrain"
    assert p.get("identity.revision") == "0f99f2d0ebe89ac095bcc5903c4dd8f72b367286"
    assert p.get("architecture.type") == "ECAPA_TDNN"
    expected = 1024 * 80 * 5 + 128 * 128 * 3 + 3072 * 3072 + 128 * 9216 + 192 * 6144 + 7205 * 192 + 1
    assert p.get("architecture.parameters") == expected
    assert p.get("architecture.output_classes") == 7205
    assert p.get("architecture.sample_rate") == 16000
    assert p.get("security.pickle_unsafe") is False and p.get("security.pickle_globals") == []
    assert "counter.ckpt" in json.dumps(p.model_dump())  # listed, not counted


def test_folder_without_tensors_is_not_a_model(tmp_path):
    d = tmp_path / "junk"
    d.mkdir()
    (d / "notes.yaml").write_text("a: 1")
    (d / "vocab.bin").write_bytes(b"\x00\x01binary-not-torch")
    (d / "counter.ckpt").write_text("12")   # "1" is a pickle opcode: must still be quiet text
    (d / "step.ckpt").write_text("7")
    assert files.discover(tmp_path) == []


def test_training_state_excluded_from_parameters(tmp_path, lens):
    d = tmp_path / "run"
    d.mkdir()
    write_zip_ckpt(d / "model.pt", {"w": ("FloatStorage", (10, 10))})
    write_zip_ckpt(d / "optimizer.pt", {"exp_avg": ("FloatStorage", (10, 10)), "exp_avg_sq": ("FloatStorage", (10, 10))})
    [p] = lens.scan(str(d))
    assert p.get("architecture.parameters") == 100


def test_safetensors_folder_counts_safetensors_and_checks_pickles(tmp_path, lens):
    from modellens.testing import make_model
    d, t = make_model(tmp_path)
    write_zip_ckpt(d / "pytorch_model.bin", {"x": ("FloatStorage", (999, 999))})
    [p] = lens.scan(str(d))
    assert p.get("architecture.parameters") == sum(a.size for a in t.values())
    assert p.get("security.pickle_unsafe") is False


def test_malicious_checkpoint_in_a_folder_is_flagged(tmp_path, lens):
    d = tmp_path / "evil"
    d.mkdir()
    write_zip_ckpt(d / "model.ckpt", {"w": ("FloatStorage", (4, 4))})
    zip_with_pickle(d / "extra.ckpt", malicious_pickle("os_system", tmp_path / "PWNED"))
    [p] = lens.scan(str(d))
    assert p.get("security.pickle_unsafe") is True and "os.system" in p.get("security.dangerous_globals")
    assert any("extra.ckpt" in f for f in p.get("security.findings"))
    from modellens.refine import add_user_corrections
    p2 = add_user_corrections(lens.get(p.id), {"security.pickle_unsafe": False})
    assert p2.get("security.pickle_unsafe") is True  # user evidence cannot hide a security finding
    assert not (tmp_path / "PWNED").exists()


# ------------------------------------------------------------------ hyperparams, labels, HF cache, families (AT 6-8)

def test_hyperparams_tags_are_data_and_foreign_calls_reported(tmp_path):
    f = tmp_path / "hyperparams.yaml"
    f.write_text(HPARAMS + "\nevil: !apply:os.system ['touch PWNED']\nincl: !include:other.yaml\n"
                 "obj: !!python/object/apply:os.system ['touch PWNED']\n")
    ev = files.speechbrain_hparams(f)
    vals = {e.field: e.value for e in ev}
    assert vals["architecture.type"] == "ECAPA_TDNN" and vals["architecture.sample_rate"] == 16000
    assert vals["architecture.input_features"] == 80 and vals["architecture.embedding_dim"] == 192
    findings = [e.value for e in ev if e.field == "security.findings"][0]
    assert any("os.system" in x for x in findings)
    assert not (tmp_path / "PWNED").exists()


@pytest.mark.quiet
def test_hyperparams_malformed_and_alias_bomb(tmp_path):
    f = tmp_path / "hyperparams.yaml"
    f.write_text("a: [unclosed\n  b: !new:x")
    ev = files.speechbrain_hparams(f)  # malformed: a finding, no crash (review m2)
    assert any(e.field == "security.findings" and any("could not be parsed" in x for x in e.value) for e in ev)
    bomb = "a: &a [x, x, x, x, x, x, x, x, x, x]\n" + "".join(
        f"{c}: &{c} [*{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}, *{p}]\n"
        for p, c in zip("abcdefgh", "bcdefghi"))
    f.write_text(bomb)
    _timed(lambda: files.speechbrain_hparams(f))


def test_label_encoder_count(tmp_path):
    f = tmp_path / "label_encoder.txt"
    f.write_text("'a' => 0\n'b' => 1\n================\n'starting_index' => 0\n")
    assert [e.value for e in files.label_encoder(f)] == [2]


def test_hf_cache_names_and_mlx_whisper(tmp_path, lens):
    snap = tmp_path / "hub" / "models--mlx-community--whisper-large-v3-turbo" / "snapshots" / "a4aaeec0"
    snap.mkdir(parents=True)
    from modellens import tensorio
    import numpy as np
    tensorio.save(snap / "weights.safetensors", {"encoder.conv1.weight": np.zeros((8, 4, 3), np.float16),
                                                 "decoder.token_embedding.weight": np.zeros((16, 8), np.float16)})
    (snap / "config.json").write_text(json.dumps({"n_mels": 128, "n_audio_layer": 32, "n_text_layer": 4,
                                                  "n_vocab": 51866}))
    [p] = lens.scan(str(tmp_path / "hub"))
    assert p.get("identity.family") == "whisper" and p.get("identity.vendor") == "OpenAI"
    assert p.get("identity.publisher") == "mlx-community" and p.get("architecture.runtime") == "mlx"
    assert p.get("identity.name") == "mlx-community/whisper-large-v3-turbo"
    assert p.get("identity.revision") == "a4aaeec0"
    hf = snap.parent.parent.parent / "models--openai--whisper-tiny" / "snapshots" / "abc"
    hf.mkdir(parents=True)
    (hf / "config.json").write_text(json.dumps({"model_type": "whisper", "vocab_size": 51865}))
    tensorio.save(hf / "model.safetensors", {"x": np.zeros((2, 2), np.float32)})
    [q] = lens.scan(str(hf))
    assert q.get("identity.family") == "whisper"


def test_single_snapshot_file_keeps_its_cache_name(tmp_path, lens):
    blobs = tmp_path / "hub" / "models--speechbrain--x" / "blobs"
    blobs.mkdir(parents=True)
    write_zip_ckpt(blobs / "deadbeef", {"w": ("FloatStorage", (3, 3))})
    snap = tmp_path / "hub" / "models--speechbrain--x" / "snapshots" / "rev1"
    snap.mkdir(parents=True)
    (snap / "embedding_model.ckpt").symlink_to(blobs / "deadbeef")
    [p] = lens.scan(str(snap / "embedding_model.ckpt"))
    assert p.get("identity.name") == "speechbrain/x" and p.get("architecture.parameters") == 9


def test_datasets_spaces_and_no_exist_are_skipped(tmp_path):
    for name in ("datasets--a--b", "spaces--a--b"):
        d = tmp_path / name / "snapshots" / "r"
        d.mkdir(parents=True)
        write_zip_ckpt(d / "x.pt", {"w": ("FloatStorage", (2, 2))})
    d = tmp_path / "models--a--b" / ".no_exist" / "r"
    d.mkdir(parents=True)
    write_zip_ckpt(d / "x.pt", {"w": ("FloatStorage", (2, 2))})
    assert files.discover(tmp_path) == []


def test_schema_has_new_fields():
    for f in ("security.pickle_unsafe", "security.pickle_globals", "security.dangerous_globals",
              "security.findings", "identity.publisher", "identity.revision", "architecture.runtime",
              "architecture.output_classes", "architecture.sample_rate", "architecture.input_features",
              "architecture.embedding_dim"):
        assert f in schemas.PROFILE_FIELDS, f
