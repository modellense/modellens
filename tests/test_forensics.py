# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.3.0 weight forensics — acceptance tests from plan v0.3.0 (incl. revisions)."""
import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from modellens import forensics, tensorio
from modellens.service import ModelLens
from modellens.testing import make_model

RNG = np.random.default_rng(1)


@pytest.fixture
def lens(tmp_path):
    return ModelLens(tmp_path / "t.db", tmp_path / "out")


def copy_model(src: Path, dst: Path, change=None, dtype=None, shards=None):
    """Copy a model, optionally transforming tensors: change(name, arr) -> arr."""
    dst.mkdir(parents=True)
    idx = tensorio.TensorIndex(src)
    tensors, dtypes = {}, {}
    for n in idx.names():
        a = idx.array(n)
        tensors[n] = change(n, a) if change else a
        dtypes[n] = dtype or idx.dtype(n)
    names = list(tensors)
    k = shards or 1
    per = -(-len(names) // k)
    for s in range(k):
        part = names[s * per:(s + 1) * per]
        tensorio.save(dst / f"model-{s}.safetensors", {n: tensors[n] for n in part}, {n: dtypes[n] for n in part})
    for f in ("config.json", "tokenizer_config.json"):
        (dst / f).write_text((src / f).read_text())
    return dst


def exp8_edit(name, a, k=8, layers=(0, 1)):
    """Remove one unit direction from k columns of down_proj in the given layers."""
    if not any(f"layers.{i}.mlp.down_proj.weight" in name for i in layers):
        return a
    u = np.ones(a.shape[0]) / np.sqrt(a.shape[0])
    cols = np.argsort(-np.abs(u @ a), kind="stable")[:k]
    out = a.astype(np.float64)
    out[:, cols] -= np.outer(u, u @ out[:, cols])
    return out.astype(np.float32)


# ------------------------------------------------------------------ TensorIndex

def test_index_reads_across_shards_without_copy(tmp_path):
    d, t = make_model(tmp_path, shards=3)
    idx = tensorio.TensorIndex(d)
    assert set(idx.names()) == set(t)
    n = "model.layers.1.mlp.down_proj.weight"
    assert np.array_equal(idx.array(n), t[n])
    assert np.array_equal(idx.array(n, rows=slice(3, 7)), t[n][3:7])
    assert isinstance(idx.raw(n), np.memmap) or isinstance(idx.raw(n).base, np.memmap)
    assert idx.total_params() == sum(a.size for a in t.values())


# ------------------------------------------------------------------ inspect

def test_inspect_flags_planted_anomalies_and_spectrum(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    w = RNG.standard_normal((64, 128)).astype(np.float32)
    w[:, 17] *= 60  # planted outlier column
    bad = RNG.standard_normal((8, 8)).astype(np.float32)
    bad[2, 3] = np.nan
    diag = np.zeros((32, 32), np.float32)
    diag[0, 0], diag[1, 1] = 5.0, 3.0
    tensorio.save(d / "model.safetensors", {"a.weight": w, "b.weight": bad, "c.weight": diag,
                                            "z.weight": np.zeros((4, 4), np.float32),
                                            "r1.weight": np.outer(RNG.standard_normal(40), RNG.standard_normal(30)).astype(np.float32)})
    rep = forensics.inspect(d)
    kinds = {(a["tensor"], a["kind"]) for a in rep["anomalies"]}
    assert ("b.weight", "nan_inf") in kinds and ("z.weight", "all_zero") in kinds
    col = next(a for a in rep["anomalies"] if a["tensor"] == "a.weight")
    assert col["kind"] == "column_norm_outlier" and col["index"] == 17
    t = {x["name"]: x for x in rep["tensors"]}
    assert t["c.weight"]["spectral_norm"] == pytest.approx(5.0, rel=1e-3) and t["c.weight"]["converged"]
    assert t["c.weight"]["stable_rank"] == pytest.approx(34 / 25, rel=1e-3)
    assert t["r1.weight"]["stable_rank"] == pytest.approx(1.0, rel=1e-3)
    assert rep["totals"]["parameters"] == 64 * 128 + 64 + 32 * 32 + 16 + 1200


# ------------------------------------------------------------------ diff + classify

def test_identical_and_resharded_identical(tmp_path):
    d, _ = make_model(tmp_path / "a")
    assert forensics.diff(d, d)["summary"]["label"] == "identical"
    re = copy_model(d, tmp_path / "b" / "m", shards=3)
    s = forensics.diff(d, re)["summary"]
    assert s["label"] == "identical" and s["weights_changed"] == 0


def test_exp8_style_edit_is_surgical_columns_rank1(tmp_path):
    # 8 layers and 8 edited columns keep the edit well under the 1% "surgical" threshold,
    # as in the article (0.016%); a 2-layer toy model would make any edit "partial".
    d, t = make_model(tmp_path / "a", hidden=64, inter=256, layers=8)
    child = copy_model(d, tmp_path / "b" / "m", change=exp8_edit)
    r = forensics.diff(d, child)
    s = r["summary"]
    assert s["label"] == "surgical" and s["scope"] == "surgical"
    assert s["tensors_changed"] == 2 and s["layers_touched"] == [0, 1]
    for name in ("model.layers.0.mlp.down_proj.weight", "model.layers.1.mlp.down_proj.weight"):
        tr = r["tensors"][name]
        assert tr["structure"] == "columns" and tr["changed_cols"] == 8 and tr["energy_rank"] == 1
    # every edited entry changed in f32 (a dense direction): 2 tensors x 64 rows (hidden) x 8 cols
    assert s["weights_changed"] == 2 * 64 * 8 and s["weights_changed_pct"] < 1


def test_precision_change_and_dense_finetune(tmp_path):
    d, _ = make_model(tmp_path / "a")  # F32 source
    bf = copy_model(d, tmp_path / "b" / "m", dtype="BF16")
    s = forensics.diff(d, bf)["summary"]
    assert s["label"] == "precision_change" and s["dtype_changes"] > 0

    def finetune(name, a):  # full-rank delta with a decaying spectrum on every tensor
        if a.ndim < 2:
            return a + 1e-3
        m, n = a.shape
        u, _ = np.linalg.qr(RNG.standard_normal((m, m)))
        v, _ = np.linalg.qr(RNG.standard_normal((n, n)))
        k = min(m, n)
        s_ = 1.0 / np.arange(1, k + 1)
        delta = (u[:, :k] * s_) @ v[:, :k].T
        return (a + 0.05 * np.linalg.norm(a) / np.linalg.norm(delta) * delta).astype(np.float32)

    ft = copy_model(d, tmp_path / "c" / "m", change=finetune)
    s = forensics.diff(d, ft)["summary"]
    assert s["label"] == "dense_finetune" and s["scope"] == "global"


def test_bf16_edit_counts_within_scope(tmp_path):
    d, _ = make_model(tmp_path / "a", dtype="BF16", hidden=64, inter=256, layers=8)
    child = copy_model(d, tmp_path / "b" / "m", change=exp8_edit)
    r = forensics.diff(d, child)
    s = r["summary"]
    assert s["label"] == "surgical" and s["tensors_changed"] == 2
    assert 0.8 * 2 * 64 * 8 <= s["weights_changed"] <= 2 * 64 * 8  # some entries round to no change


def test_missing_extra_and_shape_mismatch(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    tensorio.save(a / "model.safetensors", {"x.weight": np.ones((4, 4), np.float32), "y.weight": np.ones(3, np.float32)})
    b = tmp_path / "b"
    b.mkdir()
    tensorio.save(b / "model.safetensors", {"x.weight": np.ones((4, 5), np.float32), "z.weight": np.ones(3, np.float32)})
    r = forensics.diff(a, b)
    assert r["missing"] == ["y.weight"] and r["extra"] == ["z.weight"] and r["reshaped"] == ["x.weight"]
    assert r["summary"]["label"] != "identical"


def test_rank_above_cap_reported(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    w = RNG.standard_normal((200, 200)).astype(np.float32)
    tensorio.save(a / "m.safetensors", {"w": w})
    tensorio.save(b / "m.safetensors", {"w": w + RNG.standard_normal((200, 200)).astype(np.float32)})
    tr = forensics.diff(a, b)["tensors"]["w"]
    assert tr["energy_rank"] == ">64" and 0 < tr["energy_captured"] < 0.99


def test_diff_memory_is_blocked(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    # 64 MB tensor. Memory must scale with one row block plus the (rows x 72) rank sketch,
    # not with rows x cols: here the sketch is ~1 MB and blocks are 1 MB.
    w = RNG.standard_normal((2048, 8192)).astype(np.float32)
    tensorio.save(a / "m.safetensors", {"w": w})
    w[:, :3] += 1.0
    tensorio.save(b / "m.safetensors", {"w": w})
    del w
    tracemalloc.start()
    r = forensics.diff(a, b, block_bytes=1 << 20)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert r["tensors"]["w"]["changed_cols"] == 3
    assert peak < 32 * 2**20, f"peak {peak / 2**20:.1f} MB for a 64 MB tensor"


# ------------------------------------------------------------------ service, lineage, API


def test_endpoint_profiles_rejected(lens):
    from modellens.testing import FakeAPI
    p, _ = lens.probe("http://x/v1", "m", transport=FakeAPI(), guardrails=False)
    with pytest.raises(ValueError, match="endpoint"):
        lens.inspect(p.id)


def test_api_inspect_diff_and_root_check(tmp_path, monkeypatch):
    import threading
    import time
    import requests
    import uvicorn
    from modellens.api import create_app
    from modellens.testing import free_port as _free_port
    d, _ = make_model(tmp_path / "a", hidden=64, inter=256, layers=8)
    child = copy_model(d, tmp_path / "a" / "child", change=exp8_edit)
    monkeypatch.setenv("MODELLENS_SCAN_ROOTS", str(tmp_path / "a"))
    monkeypatch.delenv("MODELLENS_TOKEN", raising=False)
    app = create_app(ModelLens(tmp_path / "api.db", tmp_path / "out"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            requests.get(base + "/health", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    try:
        pid = requests.post(base + "/scan", json={"path": str(d)}).json()["models"][0]["id"]
        ins = requests.get(f"{base}/models/{pid}/inspect").json()
        assert ins["totals"]["parameters"] > 0
        r = requests.post(base + "/diff", json={"a": str(d), "b": str(child)}).json()
        assert r["summary"]["label"] == "surgical"
        assert requests.post(base + "/diff", json={"a": "/etc", "b": str(child)}).status_code == 403
    finally:
        server.should_exit = True


def test_smooth_spectrum_is_not_low_rank(tmp_path):
    """Field-trial finding (v0.3.0): a fine-tune-like delta with a 1/i spectrum reaches 99% energy
    at ~50 singular values on any size; without a spectral gap it must not be called low_rank."""
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    rng = np.random.default_rng(5)
    tensors_a, tensors_b = {}, {}
    for i in range(4):
        w = rng.standard_normal((256, 512)).astype(np.float32)
        u = np.linalg.qr(rng.standard_normal((256, 256)))[0]
        v = np.linalg.qr(rng.standard_normal((512, 256)))[0]
        delta = (u * (1.0 / np.arange(1, 257))) @ v.T
        tensors_a[f"model.layers.{i}.mlp.w"] = w
        tensors_b[f"model.layers.{i}.mlp.w"] = (w + 0.01 * np.linalg.norm(w) / np.linalg.norm(delta) * delta).astype(np.float32)
    tensorio.save(a / "m.safetensors", tensors_a)
    tensorio.save(b / "m.safetensors", tensors_b)
    r = forensics.diff(a, b)
    t = r["tensors"]["model.layers.0.mlp.w"]
    assert isinstance(t["energy_rank"], int) and t["energy_rank"] < 64 and t["spectral_gap"] > 0.5
    assert r["summary"]["label"] == "dense_finetune"


# ------------------------------------------------------------------ work-review fixes (work review v0.3.0)

def _two(tmp_path, ta: dict, tb: dict, da=None, db=None):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    tensorio.save(a / "m.safetensors", ta, {k: da for k in ta} if da else None)
    tensorio.save(b / "m.safetensors", tb, {k: db for k in tb} if db else None)
    return a, b


def test_rev2_nan_in_diff_is_reported_not_crash(tmp_path):
    w = RNG.standard_normal((64, 64)).astype(np.float32)
    w2 = w.copy()
    w2[3, 4] = np.nan
    w2[:, 10] += 1
    a, b = _two(tmp_path, {"w": w}, {"w": w2})
    r = forensics.diff(a, b)
    assert r["tensors"]["w"]["nan_inf_b"] == 1 and r["summary"]["nan_inf_tensors"] == 1


def test_rev3a_dtype_change_does_not_hide_a_real_edit(tmp_path):
    rng = np.random.default_rng(9)
    ta = {f"model.layers.{i}.w": rng.standard_normal((128, 128)).astype(np.float32) for i in range(6)}
    tb = {k: v + 0.5 * rng.standard_normal(v.shape).astype(np.float32) * v.std() for k, v in ta.items()}
    a, b = _two(tmp_path, ta, tb, db="BF16")
    s = forensics.diff(a, b)["summary"]
    assert s["label"] != "precision_change" and s["dtype_changes"] == 6


def test_rev3b_same_dtype_noise_is_not_precision_change(tmp_path):
    rng = np.random.default_rng(10)
    ta = {f"model.layers.{i}.w": rng.standard_normal((128, 128)).astype(np.float32) for i in range(6)}
    tb = {k: (v + 0.01 * rng.standard_normal(v.shape)).astype(np.float32) for k, v in ta.items()}
    a, b = _two(tmp_path, ta, tb)
    assert forensics.diff(a, b)["summary"]["label"] == "dense_finetune"


def test_rev4_unrelated_and_structural(tmp_path):
    a, b = _two(tmp_path, {"x": np.ones((4, 4), np.float32)}, {"y": np.ones((4, 4), np.float32)})
    assert forensics.diff(a, b)["summary"]["label"] == "incomparable"
    c, d = tmp_path / "c", tmp_path / "d"
    c.mkdir(), d.mkdir()
    tensorio.save(c / "m.safetensors", {"x": np.ones((4, 4), np.float32)})
    tensorio.save(d / "m.safetensors", {"x": np.ones((4, 4), np.float32), "extra": np.ones(3, np.float32)})
    assert forensics.diff(c, d)["summary"]["label"] == "structural"


def test_rev5_vector_only_changes(tmp_path):
    w = RNG.standard_normal((16, 16)).astype(np.float32)
    a, b = _two(tmp_path, {"w": w, "norm": np.ones(16, np.float32)}, {"w": w, "norm": np.ones(16, np.float32) + 0.1})
    assert forensics.diff(a, b)["summary"]["label"] == "vectors_only"


def test_rev6_norm_outliers_need_eight_per_kind(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    rng = np.random.default_rng(12)
    tensorio.save(d / "m.safetensors", {f"model.layers.{i}.w": rng.standard_normal((32, 32)).astype(np.float32)
                                        for i in range(4)})
    assert not [a for a in forensics.inspect(d)["anomalies"] if a["kind"] == "tensor_norm_outlier"]


def test_rev10_inf_skips_spectral_and_duplicate_names_raise(tmp_path):
    d = tmp_path / "m"
    d.mkdir()
    w = np.ones((8, 8), np.float32)
    w[0, 0] = np.inf
    tensorio.save(d / "a.safetensors", {"w": w})
    t = forensics.inspect(d)["tensors"][0]
    assert t["spectral_norm"] is None and t["nan_inf"] == 1
    tensorio.save(d / "b.safetensors", {"w": w})
    with pytest.raises(ValueError, match="duplicate"):
        tensorio.TensorIndex(d)


def test_rev1_inspect_route_requires_a_profile(tmp_path, lens):
    from modellens.service import NotFound
    with pytest.raises(NotFound):
        lens.inspect_profile("not-a-profile-id")


def test_rev8_cli_errors_are_messages_not_tracebacks(tmp_path):
    from click.testing import CliRunner
    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "c.db"), "diff", str(tmp_path / "nope")])
    assert r.exit_code != 0 and "Traceback" not in r.output and "Error" in r.output


def test_exp8_edit_at_full_64_columns(tmp_path):
    """The article's exact pattern: 64 columns in two down_proj tensors, still under 1% of weights."""
    from functools import partial
    d, _ = make_model(tmp_path / "a", hidden=64, inter=1024, layers=8)
    child = copy_model(d, tmp_path / "b" / "m", change=partial(exp8_edit, k=64))
    r = forensics.diff(d, child)
    s = r["summary"]
    assert s["label"] == "surgical" and s["weights_changed"] == 2 * 64 * 64 and s["weights_changed_pct"] < 1
    assert all(r["tensors"][f"model.layers.{i}.mlp.down_proj.weight"]["changed_cols"] == 64 for i in (0, 1))


def test_recheck_scope_for_incomparable_and_nan_reason_and_bf16_threshold(tmp_path):
    a, b = _two(tmp_path, {"x": np.ones((4, 4), np.float32)}, {"y": np.ones((4, 4), np.float32)})
    assert forensics.diff(a, b)["summary"]["scope"] == "n/a"
    w = RNG.standard_normal((32, 32)).astype(np.float32)
    w2 = w.copy()
    w2[1, 1] = np.nan
    c, d = tmp_path / "c", tmp_path / "d"
    c.mkdir(), d.mkdir()
    tensorio.save(c / "m.safetensors", {"w": w})
    tensorio.save(d / "m.safetensors", {"w": w2})
    s = forensics.diff(c, d)["summary"]
    assert "NaN/Inf" in " ".join(s["reasons"])
    # F32 -> BF16 plus 1% noise is more than BF16 rounding (~0.2%): not a precision change
    rng = np.random.default_rng(13)
    ta = {f"model.layers.{i}.w": rng.standard_normal((128, 128)).astype(np.float32) for i in range(6)}
    tb = {k: (v + 0.01 * rng.standard_normal(v.shape)).astype(np.float32) for k, v in ta.items()}
    e, f = tmp_path / "e", tmp_path / "f"
    e.mkdir(), f.mkdir()
    tensorio.save(e / "m.safetensors", ta)
    tensorio.save(f / "m.safetensors", tb, {k: "BF16" for k in tb})
    assert forensics.diff(e, f)["summary"]["label"] != "precision_change"
