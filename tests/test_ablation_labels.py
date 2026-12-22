# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`mll diff`: partial-strength and per-layer direction_ablation, and low_rank_ablation (Heretic-style ARA)."""
import json

import numpy as np
import pytest
from test_v0300_sweeps import _copy

from modellens import forensics, tensorio
from modellens.testing import make_model

HIDDEN, LAYERS = 96, 8
WRITERS = ("self_attn.o_proj.weight", "mlp.down_proj.weight")


def _unit(rng, n):
    v = rng.standard_normal(n)
    return v / np.linalg.norm(v)


def _diff(tmp_path, change, dtype="BF16", hidden=HIDDEN):
    a, _ = make_model(tmp_path / "a", dtype=dtype, hidden=hidden, inter=4 * hidden, layers=LAYERS)
    res = forensics.diff(a, _copy(a, tmp_path / "b" / "m", change))
    json.dumps(res)
    assert not [k for t in res["tensors"].values() for k in t if k.startswith("_")]
    return res["summary"]


def _layer(name):
    return int(name.split("layers.")[1].split(".")[0])


def _remove(direction, strength):
    """delta = -strength(layer) u u^T W on every output writer."""
    def change(name, a):
        if not name.endswith(WRITERS):
            return a
        u, w = direction(_layer(name)), a.astype(np.float64)
        return (w - strength(_layer(name)) * np.outer(u, u @ w)).astype(np.float32)
    return change


@pytest.mark.parametrize("dtype", ["BF16", "F16", "F32"])
def test_partial_strength_that_varies_by_layer_is_direction_ablation(tmp_path, dtype):
    u = _unit(np.random.default_rng(7), HIDDEN)
    s = _diff(tmp_path, _remove(lambda i: u, lambda i: 0.02 + 0.06 * i), dtype)
    assert s["label"] == "direction_ablation", s
    assert s["direction_ablation"]["shared"] is True and s["direction_ablation"]["min_cos"] >= 0.95


def test_weak_edit_under_bf16_rounding_needs_the_rounding_allowance(tmp_path, monkeypatch):
    u = _unit(np.random.default_rng(7), HIDDEN)
    change = _remove(lambda i: u, lambda i: 0.05)
    assert _diff(tmp_path / "x", change)["label"] == "direction_ablation"
    monkeypatch.setattr(forensics, "_rounding_ss", lambda b, dtype: 0.0)
    assert _diff(tmp_path / "y", change)["label"] != "direction_ablation"


def test_a_different_direction_removed_per_layer_is_direction_ablation(tmp_path):
    rng = np.random.default_rng(3)
    dirs = [_unit(rng, HIDDEN) for _ in range(LAYERS)]
    s = _diff(tmp_path, _remove(lambda i: dirs[i], lambda i: 0.5))
    assert s["label"] == "direction_ablation", s
    assert s["direction_ablation"]["shared"] is False and "per-layer directions" in s["reasons"][0]


def test_a_middle_band_with_its_own_related_direction_per_layer_is_direction_ablation(tmp_path):
    """Full strength over a band, neighbouring layers' directions alike, not equal."""
    rng = np.random.default_rng(9)
    base = _unit(rng, HIDDEN)
    dirs = {i: _unit(rng, HIDDEN) + base for i in range(2, 6)}
    dirs = {i: v / np.linalg.norm(v) for i, v in dirs.items()}
    s = _diff(tmp_path, _remove(lambda i: dirs.get(i, base), lambda i: 1.0 if i in dirs else 0.0))
    assert s["label"] == "direction_ablation", s
    assert s["direction_ablation"]["layers"] == [2, 3, 4, 5] and s["direction_ablation"]["shared"] is False


def _low_rank(shrink, targets=WRITERS, rank=3, layers=range(LAYERS)):
    """Rank-`rank` edits with own directions; the top one writes less (shrink) or alternately less/more along itself."""
    rng = np.random.default_rng(5)
    seen = [0]

    def change(name, a):
        if not name.endswith(targets) or _layer(name) not in layers:
            return a
        w, size = a.astype(np.float64), 0.1 * np.linalg.norm(a)
        for r in range(rank):
            u, v = _unit(rng, w.shape[0]), _unit(rng, w.shape[1])
            if r == 0:
                out = u @ w / np.linalg.norm(u @ w)
                sign = -1 if shrink or seen[0] % 2 else 1
                v = sign * 0.4 * out + np.sqrt(1 - 0.16) * (v - (v @ out) * out)
            w = w + size * 0.3 ** r * np.outer(u, v)
        seen[0] += 1
        return w.astype(np.float32)
    return change


def test_rank_3_edits_that_shrink_the_writers_are_low_rank_ablation(tmp_path):
    s = _diff(tmp_path, _low_rank(True))
    assert s["label"] == "low_rank_ablation", s
    assert s["low_rank_ablation"] == {"writers": 8, "layers": list(range(8)), "shrinking": 8, "smaller_changes": 0}
    assert "LoRA" in s["reasons"][0] and "direction_ablation" not in s


@pytest.mark.parametrize("change", [
    _low_rank(False),                                                   # writers grow as often as they shrink
    _low_rank(True, WRITERS + ("self_attn.q_proj.weight",)),            # a LoRA on more than the writers
    _low_rank(True, layers=range(3))], ids=["mixed-signs", "other-matrices", "few-layers"])
def test_ordinary_low_rank_edits_are_not_ablation(tmp_path, change):
    s = _diff(tmp_path, change, "F32")
    assert "ablation" not in s["label"], s


def test_dense_noise_is_not_ablation(tmp_path):
    rng = np.random.default_rng(1)
    s = _diff(tmp_path, lambda n, a: a if a.ndim < 2 else (a + 0.02 * a.std() * rng.standard_normal(a.shape)
                                                           ).astype(np.float32))
    assert "ablation" not in s["label"], s


# ----------------------------------------------------------------

@pytest.mark.parametrize("strength,rest", [(1.0, 0.04), (None, 1.0)], ids=["one-full-rest-weak", "one-reinitialised"])
def test_F1_one_strongly_changed_writer_does_not_hide_the_others(tmp_path, strength, rest):
    u, rng = _unit(np.random.default_rng(7), HIDDEN), np.random.default_rng(8)
    ablate = _remove(lambda i: u, lambda i: strength if i == 7 else rest)

    def change(name, a):
        if strength is None and name.endswith(WRITERS) and _layer(name) == 7:
            return (3 * a.std() * rng.standard_normal(a.shape)).astype(np.float32)
        return a if name.endswith(WRITERS) and strength is None and _layer(name) == 7 else (
            _remove(lambda i: u, lambda i: rest)(name, a) if strength is None else ablate(name, a))
    s = _diff(tmp_path, change, "F32")
    assert s["label"] == "direction_ablation" and s["direction_ablation"]["writers"] >= 7, s


def test_F1_negligible_writers_are_left_out(tmp_path):
    """Merge noise on a few writers (as in the real Heretic child) does not count against the edited ones."""
    u, rng = _unit(np.random.default_rng(7), HIDDEN), np.random.default_rng(8)

    def change(name, a):
        if name.endswith(WRITERS) and _layer(name) < 3:
            return (a + 1e-5 * a.std() * rng.standard_normal(a.shape)).astype(np.float32)
        return _remove(lambda i: u, lambda i: 0.5)(name, a)
    s = _diff(tmp_path, change, "F32")
    assert s["label"] == "direction_ablation" and s["direction_ablation"]["layers"] == [3, 4, 5, 6, 7], s


def test_F2_stored_zeros_have_no_rounding_error():
    b = np.array([0.0, 1.0, -0.75, 2.0 ** -140])
    want = ((2.0 ** -7) ** 2 + (2.0 ** -8) ** 2 + (2.0 ** -133) ** 2) / 12
    assert forensics._rounding_ss(b, "BF16") == pytest.approx(want)
    assert forensics._rounding_ss(np.zeros(5), "F16") == 0.0 and forensics._rounding_ss(b, "F32") == 0.0


def test_F2_zero_columns_do_not_hide_an_ablation(tmp_path):
    a, _ = make_model(tmp_path / "a", dtype="BF16", hidden=HIDDEN, inter=4 * HIDDEN, layers=LAYERS)

    def zeros(name, w):
        if name.endswith(WRITERS):
            w = 0.001 * w / w.std()
            w[:, ::10] = 0
        return w.astype(np.float32)
    base = _copy(a, tmp_path / "z" / "m", zeros)
    u = _unit(np.random.default_rng(7), HIDDEN)
    child = _copy(base, tmp_path / "b" / "m", _remove(lambda i: u, lambda i: 1.0))
    assert forensics.diff(base, child)["summary"]["label"] == "direction_ablation"


def test_F3_mostly_dense_deltas_are_not_low_rank_ablation(tmp_path):
    rng, edit = np.random.default_rng(2), _low_rank(True, rank=1)

    def change(name, a):
        b = edit(name, a)
        if b is a:
            return a
        size = np.linalg.norm(b.astype(np.float64) - a)                 # 60 % of the energy is dense noise
        return (b + np.sqrt(1.5) * size / np.sqrt(a.size) * rng.standard_normal(a.shape)).astype(np.float32)
    assert "ablation" not in _diff(tmp_path, change, "F32", hidden=512)["label"]


@pytest.mark.parametrize("other", ["embed_tokens.weight", "lm_head.weight"])
def test_F4_a_change_outside_the_layers_is_not_low_rank_ablation(tmp_path, other):
    rng, edit, hit = np.random.default_rng(2), _low_rank(True), []

    def change(name, a):
        if name.endswith(other):
            hit.append(name)
            return (a + 0.05 * a.std() * rng.standard_normal(a.shape)).astype(np.float32)
        return edit(name, a)
    s = _diff(tmp_path, change)
    assert hit and "ablation" not in s["label"], s


@pytest.mark.parametrize("label", ["direction_ablation", "low_rank_ablation"])
def test_R1_merge_noise_on_most_writers_does_not_hide_a_band(tmp_path, label):
    """4 of 12 layers edited (8 of 24 writers), merge noise on the rest."""
    u, rng = _unit(np.random.default_rng(7), HIDDEN), np.random.default_rng(8)
    band = range(4, 8)
    edit = _remove(lambda i: u, lambda i: 1.0) if label == "direction_ablation" else _low_rank(True, layers=band)

    def change(name, a):
        if name.endswith(WRITERS) and _layer(name) not in band:
            return (a + 1e-5 * a.std() * rng.standard_normal(a.shape)).astype(np.float32)
        return edit(name, a)
    a, _ = make_model(tmp_path / "a", hidden=HIDDEN, inter=4 * HIDDEN, layers=12)
    idx = tensorio.TensorIndex(a)                                       # make_model has no o_proj: add one per layer
    t = {n: idx.array(n) for n in idx.names()}
    t |= {f"model.layers.{i}.self_attn.o_proj.weight": rng.standard_normal((HIDDEN, HIDDEN)).astype(np.float32) * 0.02
          for i in range(12)}
    for d, f in (("p", lambda n, w: w), ("c", change)):
        (tmp_path / d).mkdir()
        tensorio.save(tmp_path / d / "model.safetensors", {n: f(n, w) for n, w in t.items()}, {n: "F32" for n in t})
    s = forensics.diff(tmp_path / "p", tmp_path / "c")["summary"]
    assert s["label"] == label and s[label]["layers"] == [4, 5, 6, 7], s
    if label == "low_rank_ablation":
        assert s["reasons"][0].startswith("apart from far smaller changes, only")
