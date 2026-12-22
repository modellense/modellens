# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Weight forensics: read weights directly, without running the model (v0.3.0).

inspect(path)   per-tensor statistics, spectral norm / stable rank, anomalies
diff(a, b)      what changed between two models, where, and what kind of change it is

Everything streams through memory-mapped row blocks, so memory stays near one block
plus a few small (rows x 72) sketches, whatever the model size.

Classification (thresholds below are part of the public contract; see the docs):
  scope      none | surgical (< SURGICAL_WEIGHTS of weights and <= SURGICAL_TENSORS of tensors)
             | partial | global (>= GLOBAL_TENSORS of tensors changed)
  structure  per tensor: columns | rows | block | dense (changed rows/cols share <= SPARSE_SHARE)
  rank       per tensor: energy rank (singular values for ENERGY of ||delta||^2), numeric rank, and the
             spectral gap sigma[r]/sigma[r-1]; "low rank" needs both a small energy rank and a gap < GAP
  label      first match: incomparable -> identical -> structural -> vectors_only -> precision_change
             -> direction_ablation -> surgical -> low_rank_ablation -> low_rank -> dense_finetune
  direction_ablation (v0.30.0; partial strength and per-layer directions v0.65.0): at least ABLATION_SHARE of the changed
             output-writing matrices (OUTPUT_WRITERS) have a dense delta (structure "dense") whose top singular value
             holds >= ABLATION_ENERGY of its energy, not counting what rounding to the stored dtype adds, with a gap
             sigma[1]/sigma[0] < GAP; they span >= ABLATION_MIN_LAYERS layers; and either each one's residual-side
             singular vector u has |cos| >= ABLATION_COS with their common direction, or each delta is a removal of its
             own direction, delta = -s u u^T W (cos(u^T delta, u^T W) <= -ABLATION_COS). Consistent with removing a
             direction (as abliteration does); nothing more is claimed.
  low_rank_ablation (v0.65.0): only output-writing matrices changed; at least ABLATION_SHARE of them have a dense delta
             of rank <= ABLATION_RANK (its first ABLATION_RANK singular values hold >= ABLATION_ENERGY of the energy,
             counted as above, and sigma[ABLATION_RANK]/sigma[0] < GAP), at least
             ABLATION_LR_WRITERS of them over ABLATION_LR_LAYERS layers; and in >= ABLATION_SHRINK of those the edit
             reduces what the matrix writes along its own top direction (cos(u^T delta, u^T W) < 0). Consistent with
             arbitrary-rank ablation (Heretic's ARA), whose directions differ per matrix; weaker evidence than
             direction_ablation: a small LoRA trained on these matrices alone can look alike.
  Both leave out changes below ABLATION_NEGLIGIBLE of the writers' median relative change, or, when the pattern does not
  hold then, of their largest (direction_ablation is tried over all writers first). The vectors are internal: never in
  --json or stored output.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .tensorio import TensorIndex


def open_index(path: str | Path):
    """TensorIndex for safetensors (as before); CheckpointIndex for PyTorch checkpoint files and folders without
    safetensors (v0.10.0). Both expose the same interface, so every statistic and threshold is shared."""
    from .ckptio import CheckpointIndex, is_checkpoint_path
    return CheckpointIndex(path) if is_checkpoint_path(Path(path)) else TensorIndex(path)


def _close(*idxs) -> None:
    for i in idxs:
        if hasattr(i, "close"):
            i.close()


def _source(idx) -> dict:
    return {"format": getattr(idx, "format", "safetensors"), "skipped": list(getattr(idx, "skipped", [])),
            **({"notes": idx.notes} if getattr(idx, "notes", None) else {})}

SURGICAL_WEIGHTS = 0.01
SURGICAL_TENSORS = 0.10
GLOBAL_TENSORS = 0.90
SPARSE_SHARE = 0.5
ENERGY = 0.99
RANK_CAP = 64
OVERSAMPLE = 8
NUMERIC_RTOL = 1e-4
LOW_RANK_SHARE = 0.90
GAP = 0.1  # low rank needs a cliff: sigma[r] / sigma[r-1] below this right after the energy rank
PRECISION_REL = 2e-2  # same-dtype re-quantization (int8-grid) ceiling
# dtype changes: the change must be within what rounding to the new dtype can explain
PRECISION_REL_BY_DTYPE = {"BF16": 6e-3, "F16": 1e-3, "F32": 1e-6, "F64": 1e-12}
PRECISION_FLAT = 0.10  # stable rank / min(m, n) above this = noise-like (flat) spectrum
OUTLIER_SIGMA = 6.0
NORM_Z_TENSOR = 6.0
NORM_Z_VECTOR = 10.0
POWER_ITERS = 30
POWER_TOL = 1e-3
SPECTRAL_MAX_ELEMENTS = 16_000_000
# v0.30.0 (Part B): the direction_ablation label
ABLATION_SHARE = 0.75
ABLATION_MIN_LAYERS = 2
ABLATION_COS = 0.95
ABLATION_ENERGY = 0.98
# v0.65.0: partial-strength edits, per-layer directions and arbitrary-rank ablation
ABLATION_NEGLIGIBLE = 0.05
ABLATION_RANK = 4
ABLATION_LR_WRITERS = 8
ABLATION_LR_LAYERS = 4
ABLATION_SHRINK = 0.90
FLOAT_BITS = {"BF16": (8, -133), "F16": (11, -24)}  # significand bits, exponent of the smallest subnormal
from .tensornames import LAYER_RE, kind_of, layer_of, stack_of  # noqa: E402,F401  (re-exported, v0.13.0)

# Output-writing matrices (they write into the residual stream) by name suffix, with the side of the stored matrix that
# lives in the residual stream: HF Linear weights are [out, in] (the left singular vector); GPT-2 Conv1D `c_proj` is
# [in, out] (the right one), recognised only in a `h.<n>.` stack (transformer.h.*.attn|mlp.c_proj.weight).
OUTPUT_WRITERS = ((".o_proj.weight", "left"), (".down_proj.weight", "left"), (".out_proj.weight", "left"),
                  (".wo.weight", "left"), (".w2.weight", "left"), (".dense_4h_to_h.weight", "left"),
                  (".attn.c_proj.weight", "right"), (".mlp.c_proj.weight", "right"))


def writer_side(name: str) -> str | None:
    """"left"/"right" for an output-writing matrix inside a layer stack, else None."""
    if layer_of(name) is None:
        return None
    for suffix, side in OUTPUT_WRITERS:
        if name.endswith(suffix):
            if side == "right" and (stack_of(name) or "").split(".")[-1] != "h":
                return None
            return side
    return None


def _robust_z(x: np.ndarray) -> np.ndarray:
    med = np.median(x)
    mad = np.median(np.abs(x - med)) * 1.4826
    if mad == 0:
        mad = np.std(x) or 1.0
    return (x - med) / mad


def _as2d(a: np.ndarray) -> np.ndarray:
    return a.reshape(a.shape[0], -1) if a.ndim > 2 else a


# ------------------------------------------------------------------ inspect

def _power_iteration(idx: TensorIndex, name: str, block_bytes: int) -> tuple[float, bool]:
    shape = idx.shape(name)
    n = int(np.prod(shape[1:]))
    v = np.random.default_rng(0).standard_normal(n)
    v /= np.linalg.norm(v)
    sigma, converged = 0.0, False
    for _ in range(POWER_ITERS):
        w = np.zeros(n)
        for rows in idx.row_blocks(name, block_bytes):
            blk = _as2d(idx.array(name, rows)).astype(np.float64)
            w += blk.T @ (blk @ v)
        new = float(np.sqrt(np.linalg.norm(w)))
        norm_w = np.linalg.norm(w)
        if norm_w == 0:
            return 0.0, True
        v = w / norm_w
        if sigma and abs(new - sigma) <= POWER_TOL * new:
            sigma, converged = new, True
            break
        sigma = new
    return sigma, converged


def inspect_tensor(idx: TensorIndex, name: str, block_bytes: int = 64 << 20, spectral: bool = True) -> dict:
    shape = idx.shape(name)
    n = idx.numel(name)
    s = ss = 0.0
    absmax = 0.0
    zeros = bad = 0
    col_ss = np.zeros(int(np.prod(shape[1:])) if len(shape) >= 2 else 0)
    row_ss = []
    for rows in idx.row_blocks(name, block_bytes):
        blk = idx.array(name, rows).astype(np.float64)
        finite = np.isfinite(blk)
        bad += int(blk.size - finite.sum())
        b = np.where(finite, blk, 0.0)
        s += float(b.sum())
        ss += float((b * b).sum())
        absmax = max(absmax, float(np.abs(b).max()) if b.size else 0.0)
        zeros += int((b == 0).sum())
        if len(shape) >= 2:
            b2 = _as2d(b)
            col_ss += (b2 * b2).sum(axis=0)
            row_ss.append((b2 * b2).sum(axis=1))
    mean = s / n if n else 0.0
    std = float(np.sqrt(max(0.0, ss / n - mean * mean))) if n else 0.0
    out = 0
    if std > 0:  # second pass for the outlier fraction (cheap: memory-mapped)
        for rows in idx.row_blocks(name, block_bytes):
            blk = idx.array(name, rows)
            out += int((np.abs(np.nan_to_num(blk) - mean) > OUTLIER_SIGMA * std).sum())
    rec: dict[str, Any] = {"name": name, "shape": shape, "dtype": idx.dtype(name), "numel": n,
                           "layer": layer_of(name), "fro_norm": float(np.sqrt(ss)), "abs_max": absmax,
                           "mean": mean, "std": std, "zero_fraction": zeros / n if n else 0.0,
                           "nan_inf": bad, "outlier_fraction": out / n if n else 0.0}
    if len(shape) >= 2 and n:
        rows_ss = np.concatenate(row_ss)
        cz, rz = _robust_z(np.sqrt(col_ss)), _robust_z(np.sqrt(rows_ss))
        rec["max_col_norm_z"] = {"index": int(np.argmax(cz)), "z": float(cz.max())}
        rec["max_row_norm_z"] = {"index": int(np.argmax(rz)), "z": float(rz.max())}
        if spectral and n <= SPECTRAL_MAX_ELEMENTS and ss > 0 and not bad:
            sig, conv = _power_iteration(idx, name, block_bytes)
            rec.update(spectral_norm=sig, converged=conv, stable_rank=ss / (sig * sig) if sig else None)
        else:
            rec.update(spectral_norm=None, converged=None, stable_rank=None)
    return rec


def inspect(path: str | Path, spectral: bool = True, block_bytes: int = 64 << 20) -> dict:
    idx = open_index(path)
    try:
        tensors = [inspect_tensor(idx, n, block_bytes, spectral) for n in idx.names()]
    finally:
        _close(idx)
    anomalies = []
    for t in tensors:
        if t["nan_inf"]:
            anomalies.append({"tensor": t["name"], "kind": "nan_inf", "count": t["nan_inf"]})
        if t["numel"] and t["zero_fraction"] == 1.0:
            anomalies.append({"tensor": t["name"], "kind": "all_zero"})
        for axis in ("col", "row"):
            z = t.get(f"max_{axis}_norm_z")
            if z and z["z"] > NORM_Z_VECTOR:
                anomalies.append({"tensor": t["name"], "kind": f"{'column' if axis == 'col' else 'row'}_norm_outlier",
                                  "index": z["index"], "z": round(z["z"], 1)})
    by_kind: dict[str, list[dict]] = {}
    for t in tensors:
        if t["layer"] is not None:
            by_kind.setdefault(kind_of(t["name"]), []).append(t)
    for kind, group in by_kind.items():
        if len(group) >= 8:
            norms = np.array([g["fro_norm"] for g in group])
            med = np.median(norms)
            mad = max(np.median(np.abs(norms - med)) * 1.4826, 0.01 * med)
            z = (norms - med) / mad if mad else np.zeros_like(norms)
            for g, zi in zip(group, z):
                if abs(zi) > NORM_Z_TENSOR:
                    anomalies.append({"tensor": g["name"], "kind": "tensor_norm_outlier", "z": round(float(zi), 1),
                                      "compared_with": kind})
    layers: dict[int, dict] = {}
    for t in tensors:
        if t["layer"] is not None:
            L = layers.setdefault(t["layer"], {"tensors": 0, "parameters": 0, "fro_norm_sq": 0.0})
            L["tensors"] += 1
            L["parameters"] += t["numel"]
            L["fro_norm_sq"] += t["fro_norm"] ** 2
    dtypes: dict[str, int] = {}
    for t in tensors:
        dtypes[t["dtype"]] = dtypes.get(t["dtype"], 0) + t["numel"]
    return {"path": str(path), **_source(idx), "tensors": tensors, "anomalies": anomalies,
            "layers": {k: {**v, "fro_norm": float(np.sqrt(v.pop("fro_norm_sq")))} for k, v in sorted(layers.items())},
            "totals": {"tensors": len(tensors), "parameters": sum(t["numel"] for t in tensors), "dtypes": dtypes,
                       "anomalies": len(anomalies)}}


# ------------------------------------------------------------------ diff

def _delta_block(ia: TensorIndex, ib: TensorIndex, name: str, rows: slice) -> np.ndarray:
    """Delta for the rank sketch; non-finite entries are zeroed (they are counted separately)."""
    d = _as2d(ib.array(name, rows).astype(np.float64) - ia.array(name, rows).astype(np.float64))
    return np.nan_to_num(d, nan=0.0, posinf=0.0, neginf=0.0)


def _changed_mask(ia: TensorIndex, ib: TensorIndex, name: str, rows: slice, same_dtype: bool) -> np.ndarray:
    if same_dtype:
        ra, rb = ia.raw(name), ib.raw(name)
        if ra.ndim == 0:               # 0-d tensors (e.g. BatchNorm num_batches_tracked): no rows (v0.10.0)
            a, b = np.asarray(ra).reshape(1), np.asarray(rb).reshape(1)
        else:
            a, b = np.asarray(ra[rows]), np.asarray(rb[rows])
        if a.dtype.kind == "f":  # compare bit patterns: exact, and NaN-safe
            a = a.view(np.dtype(f"u{a.dtype.itemsize}"))
            b = b.view(np.dtype(f"u{b.dtype.itemsize}"))
        return _as2d(a != b) if a.ndim >= 2 else (a != b)
    a, b = ia.array(name, rows), ib.array(name, rows)
    m = a != b
    return _as2d(m) if m.ndim >= 2 else m


def _rounding_ss(b: np.ndarray, dtype: str) -> float:
    """Expected ||error||^2 of having rounded to `dtype` to get the stored values b (ulp^2 / 12 per value); 0 for dtypes
    whose rounding is far below any edit."""
    if dtype not in FLOAT_BITS:
        return 0.0
    bits, tiny = FLOAT_BITS[dtype]
    ulp = np.where(b != 0, np.ldexp(1.0, np.maximum(np.frexp(b)[1] - bits, tiny)), 0.0)   # frexp(0) has exponent 0
    return float((ulp * ulp).sum() / 12.0)


def _write_cos(ia, ib, name, vec: np.ndarray, side: str, n: int, blocks) -> float | None:
    """cos between what the delta and what the original matrix write along the residual direction vec: -1 when the
    edit removes a share of vec's own output (delta = -s u u^T W), about 0 for an unrelated edit."""
    if side == "left":
        old, new = np.zeros(n), np.zeros(n)
    else:
        old, new = [], []
    off = 0
    for r in blocks:
        w = np.nan_to_num(_as2d(ia.array(name, r).astype(np.float64)), nan=0.0, posinf=0.0, neginf=0.0)
        d = _delta_block(ia, ib, name, r)
        if side == "left":
            u = vec[off:off + w.shape[0]]
            old += u @ w
            new += u @ d
            off += w.shape[0]
        else:
            old.append(w @ vec)
            new.append(d @ vec)
    if side == "right":
        old, new = np.concatenate(old), np.concatenate(new)
    scale = float(np.linalg.norm(old) * np.linalg.norm(new))
    return float(old @ new) / scale if scale > 0 else None


def _rank_profile(ia, ib, name, shape, delta_ss, block_bytes, side: str | None = None, rounding_ss: float = 0.0) -> dict:
    """Randomized range finder over row blocks: top singular values of the delta.

    Memory is O((rows + cols) x 72) float32 for the sketches plus one row block,
    never rows x cols. v0.30.0: `side` (an output writer) also keeps, under private `_` keys that `diff` removes, the
    top singular value's energy share (without `rounding_ss`, the expected energy of rounding to the stored dtype),
    sigma[1]/sigma[0], sigma[ABLATION_RANK]/sigma[0], the residual-side top singular vector (float32) and `_write_cos`.
    """
    m, n = shape[0], int(np.prod(shape[1:]))
    k = min(RANK_CAP + OVERSAMPLE, m, n)
    omega = np.random.default_rng(0).standard_normal((n, k)).astype(np.float32)
    blocks = list(ia.row_blocks(name, block_bytes))
    f32 = lambda r: _delta_block(ia, ib, name, r).astype(np.float32)  # noqa: E731
    y = np.empty((m, k), np.float32)
    off = 0
    for r in blocks:
        d = f32(r)
        y[off:off + d.shape[0]] = d @ omega
        off += d.shape[0]
    del omega
    for _ in range(2):  # power iterations sharpen the spectrum estimate
        z = np.zeros((n, k), np.float32)
        off = 0
        for r in blocks:
            d = f32(r)
            z += d.T @ y[off:off + d.shape[0]]
            off += d.shape[0]
        z = np.linalg.qr(z)[0].astype(np.float32)
        off = 0
        for r in blocks:
            d = f32(r)
            y[off:off + d.shape[0]] = d @ z
            off += d.shape[0]
        del z
    q = np.linalg.qr(y)[0].astype(np.float32)
    del y
    bsmall = np.zeros((q.shape[1], n), np.float64)
    off = 0
    for r in blocks:
        d = _delta_block(ia, ib, name, r)
        bsmall += q[off:off + d.shape[0]].T.astype(np.float64) @ d
        off += d.shape[0]
    private: dict[str, Any] = {}
    if side is not None:
        u_s, s, vt = np.linalg.svd(bsmall, full_matrices=False)
        if s.size and s[0] > 0 and delta_ss:
            vec = (q.astype(np.float64) @ u_s[:, 0]) if side == "left" else vt[0]
            signal = delta_ss - rounding_ss
            private = {"_share": float(min(1.0, s[0] ** 2 / signal)) if signal > 0 else 0.0,
                       "_gap01": float(s[1] / s[0]) if s.size > 1 else 0.0,
                       "_sharek": float(min(1.0, (s[:ABLATION_RANK] ** 2).sum() / signal)) if signal > 0 else 0.0,
                       "_gapk": float(s[ABLATION_RANK] / s[0]) if s.size > ABLATION_RANK else 0.0,
                       "_vec": np.asarray(vec, dtype=np.float32),
                       "_cos": _write_cos(ia, ib, name, np.asarray(vec, dtype=np.float64), side, n, blocks)}
    else:
        s = np.linalg.svd(bsmall, compute_uv=False)
    energy = np.cumsum(s ** 2) / delta_ss if delta_ss else np.ones_like(s)
    reach = np.nonzero(energy >= ENERGY)[0]
    full = min(m, n) <= k  # the sketch spans the whole space: the spectrum is exact
    if reach.size and (reach[0] < RANK_CAP or full):
        e_rank: int | str = int(reach[0]) + 1
    else:
        e_rank = f">{RANK_CAP}"
    numeric = int((s > s[0] * NUMERIC_RTOL).sum()) if s.size and s[0] > 0 else 0
    gap = None
    if isinstance(e_rank, int):
        gap = float(s[e_rank] / s[e_rank - 1]) if e_rank < len(s) and s[e_rank - 1] > 0 else 0.0
    return {"energy_rank": e_rank, "energy_captured": float(min(1.0, energy[min(len(s), RANK_CAP) - 1])) if s.size else 0.0,
            "numeric_rank": numeric if (numeric < RANK_CAP or full) else f">{RANK_CAP}",
            "top_singular_values": [float(x) for x in s[:8]], "spectral_gap": gap,
            "stable_rank": float(delta_ss / (s[0] ** 2)) if s.size and s[0] > 0 else None, **private}


GRID_LEVELS = 256  # int8-style re-quantization leaves at most this many distinct values per row


def _quant_grid(ia: TensorIndex, ib: TensorIndex, name: str, shape: list[int]) -> bool:
    """True when B's rows sit on a small value grid that A's rows do not (re-quantized copy)."""
    rows = np.linspace(0, shape[0] - 1, num=min(8, shape[0]), dtype=int)
    ub = [np.unique(_as2d(ib.array(name, slice(r, r + 1)))).size for r in rows]
    ua = [np.unique(_as2d(ia.array(name, slice(r, r + 1)))).size for r in rows]
    return max(ub) <= GRID_LEVELS and min(ua) > max(ub)


def diff_tensor(ia: TensorIndex, ib: TensorIndex, name: str, block_bytes: int = 64 << 20) -> dict:
    shape = ia.shape(name)
    da, db = ia.dtype(name), ib.dtype(name)
    same = da == db
    changed = 0
    d_ss = a_ss = r_ss = 0.0
    side = writer_side(name) if len(shape) == 2 else None
    nan_a = nan_b = 0
    is2d = len(shape) >= 2
    rows_changed = []
    cols_changed = np.zeros(int(np.prod(shape[1:])), dtype=bool) if is2d else None
    for rows in ia.row_blocks(name, block_bytes):
        mask = _changed_mask(ia, ib, name, rows, same)
        changed += int(mask.sum())
        if is2d:
            rows_changed.append(mask.any(axis=1))
            cols_changed |= mask.any(axis=0)
        a = ia.array(name, rows).astype(np.float64)
        b = ib.array(name, rows).astype(np.float64)
        fa, fb = np.isfinite(a), np.isfinite(b)
        nan_a += int(a.size - fa.sum())
        nan_b += int(b.size - fb.sum())
        if mask.any():
            d = np.where(fa & fb, b - a, 0.0)
            d_ss += float((d * d).sum())
            if side is not None:
                r_ss += _rounding_ss(np.where(fb, b, 0.0), db)
        a_ss += float(np.where(fa, a * a, 0.0).sum())
    n = ia.numel(name)
    rec: dict[str, Any] = {"shape": shape, "dtype_a": da, "dtype_b": db, "layer": layer_of(name),
                           "changed": changed, "changed_fraction": changed / n if n else 0.0,
                           "nan_inf_a": nan_a, "nan_inf_b": nan_b,
                           "relative_change": float(np.sqrt(d_ss / a_ss)) if a_ss else (float("inf") if d_ss else 0.0)}
    if is2d and changed and same:
        rec["quant_grid"] = _quant_grid(ia, ib, name, shape)
    if is2d and changed:
        rc = np.concatenate(rows_changed)
        n_rows, n_cols = int(rc.sum()), int(cols_changed.sum())
        rf, cf = n_rows / shape[0], n_cols / cols_changed.size
        structure = ("block" if rf <= SPARSE_SHARE and cf <= SPARSE_SHARE else
                     "columns" if cf <= SPARSE_SHARE else "rows" if rf <= SPARSE_SHARE else "dense")
        rec.update(changed_rows=n_rows, changed_cols=n_cols, structure=structure,
                   **_rank_profile(ia, ib, name, shape, d_ss, block_bytes, side, r_ss))
        if side is not None:
            rec["_writer"] = side
        if n_cols <= 256:
            rec["changed_col_indices"] = np.nonzero(cols_changed)[0].tolist()
        rec["rank_ratio"] = (rec["stable_rank"] / min(shape[0], cols_changed.size)) if rec.get("stable_rank") else None
    elif changed:
        rec["structure"] = "vector"
    return rec


def _is_low_rank(t: dict) -> bool:
    r = t.get("energy_rank")
    if not isinstance(r, int):
        return False
    m, n = t["shape"][0], int(np.prod(t["shape"][1:]))
    gap = t.get("spectral_gap")
    return r <= min(RANK_CAP, max(1, min(m, n) // 4)) and gap is not None and gap < GAP


def _floors(writers: list[dict]) -> list[float]:
    """Relative changes below which a change is negligible, in the order to try: by the median writer (one outlier moves
    nothing), then by the largest (most writers may carry only merge noise)."""
    rel = [v["relative_change"] for v in writers]
    return [ABLATION_NEGLIGIBLE * float(np.median(rel)), ABLATION_NEGLIGIBLE * max(rel)]


def _layers(recs: list[dict]) -> list[int]:
    return sorted({v["layer"] for v in recs if v.get("layer") is not None})


def direction_ablation(changed: dict[str, dict]) -> dict | None:
    """v0.30.0: the direction_ablation pattern over the changed tensors (see the module docstring), or None.
    Returns {writers, layers, min_cos, shared}; never a vector. `shared` False (v0.65.0): each matrix lost its own
    direction, and min_cos is then the weakest removal match instead of the weakest match with a common direction."""
    writers = [v for v in changed.values() if v.get("_writer") and "energy_rank" in v]
    if not writers:
        return None
    for floor in (0.0, *_floors(writers)):
        found = _directions([v for v in writers if v["relative_change"] >= floor])
        if found:
            return found
    return None


def _directions(writers: list[dict]) -> dict | None:
    counted = [v for v in writers if v.get("_vec") is not None and v.get("structure") == "dense"
               and v.get("_share", 0.0) >= ABLATION_ENERGY and v.get("_gap01", 1.0) < GAP]
    if not counted or len(counted) < ABLATION_SHARE * len(writers):
        return None
    layers = _layers(counted)
    if len(layers) < ABLATION_MIN_LAYERS:
        return None
    if len({v["_vec"].size for v in counted}) == 1:
        m = np.stack([v["_vec"].astype(np.float64) for v in counted])
        norms = np.linalg.norm(m, axis=1)
        if np.all(norms > 0):
            m = m / norms[:, None]
            low = float(np.abs(m @ np.linalg.svd(m, full_matrices=False)[2][0]).min())
            if low >= ABLATION_COS:
                return {"writers": len(counted), "layers": layers, "min_cos": round(low, 4), "shared": True}
    removed = [v for v in counted if v.get("_cos") is not None and v["_cos"] <= -ABLATION_COS]
    layers = _layers(removed)
    if len(removed) < ABLATION_SHARE * len(writers) or len(layers) < ABLATION_MIN_LAYERS:
        return None
    return {"writers": len(removed), "layers": layers, "min_cos": round(min(-v["_cos"] for v in removed), 4),
            "shared": False}


def low_rank_ablation(changed: dict[str, dict]) -> dict | None:
    """v0.65.0: the low_rank_ablation pattern (see the module docstring), or None. Returns {writers, layers, shrinking,
    smaller_changes}: the last counts the changed tensors left out as negligible."""
    writers = [v for v in changed.values() if v.get("_writer") and "energy_rank" in v]
    if not writers:
        return None
    for floor in _floors(writers):
        edited = [v for v in changed.values() if v["relative_change"] >= floor]
        found = _low_rank_writers(edited)
        if found:
            return found | {"smaller_changes": len(changed) - len(edited)}
    return None


def _low_rank_writers(writers: list[dict]) -> dict | None:
    if any(not v.get("_writer") for v in writers):
        return None
    counted = [v for v in writers if v.get("_cos") is not None and v.get("structure") == "dense"
               and v.get("_gapk", 1.0) < GAP and v.get("_sharek", 0.0) >= ABLATION_ENERGY]
    layers = _layers(counted)
    shrinking = sum(v["_cos"] < 0 for v in counted)
    if (len(counted) < max(ABLATION_LR_WRITERS, ABLATION_SHARE * len(writers)) or len(layers) < ABLATION_LR_LAYERS
            or shrinking < ABLATION_SHRINK * len(counted)):
        return None
    return {"writers": len(counted), "layers": layers, "shrinking": shrinking}


def classify(tensors: dict[str, dict], total_params: int, n_tensors: int, missing, extra, reshaped) -> dict:
    changed = {k: v for k, v in tensors.items() if v["changed"]}
    weights_changed = sum(v["changed"] for v in changed.values())
    dtype_changes = sum(1 for v in tensors.values() if v["dtype_a"] != v["dtype_b"])
    layers = sorted({v["layer"] for v in changed.values() if v["layer"] is not None})
    frac_w = weights_changed / total_params if total_params else 0.0
    frac_t = len(changed) / n_tensors if n_tensors else 0.0
    if not changed and not (missing or extra or reshaped):
        scope = "none"
    elif frac_t >= GLOBAL_TENSORS:
        scope = "global"
    elif frac_w < SURGICAL_WEIGHTS and frac_t <= SURGICAL_TENSORS:
        scope = "surgical"
    else:
        scope = "partial"
    mats = [v for v in changed.values() if "energy_rank" in v]
    rel = float(np.median([v["relative_change"] for v in changed.values()])) if changed else 0.0
    flat = [v["rank_ratio"] for v in mats if v.get("rank_ratio") is not None]
    flat_spectrum = bool(flat) and float(np.median(flat)) > PRECISION_FLAT
    noise_like = flat_spectrum and rel < PRECISION_REL
    targets = {v["dtype_b"] for v in changed.values() if v["dtype_a"] != v["dtype_b"]}
    dtype_ceiling = max((PRECISION_REL_BY_DTYPE.get(t, PRECISION_REL) for t in targets), default=PRECISION_REL)
    rounding_like = flat_spectrum and rel < dtype_ceiling
    dtype_changed = [v for v in changed.values() if v["dtype_a"] != v["dtype_b"]]
    grids = [v for v in mats if v.get("quant_grid")]
    abl = direction_ablation(changed)
    lr_abl = low_rank_ablation(changed) if abl is None else None
    reasons = []
    if n_tensors == 0:
        label, reasons = "incomparable", ["no tensors with the same name and shape"]
    elif scope == "none":
        label = "identical"
    elif not changed:
        label, reasons = "structural", ["only tensors added, removed or reshaped"]
    elif not mats:
        label, reasons = "vectors_only", ["only 1-D tensors (norms, biases) changed"]
    elif len(dtype_changed) >= GLOBAL_TENSORS * len(changed) and rounding_like:
        label, reasons = "precision_change", [f"stored dtype changed; tiny noise-like change (median relative {rel:.1e})"]
    elif len(grids) >= GLOBAL_TENSORS * len(mats) and noise_like:
        label, reasons = "precision_change", ["same dtype, but values now sit on a quantization grid (re-quantized copy)"]
    elif abl is not None:
        label, reasons = "direction_ablation", [
            f"rank-1 edits share one residual-stream direction across {len(abl['layers'])} layers: consistent with "
            "removing one direction, as abliteration does" if abl["shared"] else
            f"rank-1 edits each remove one residual-stream direction, not the same one, across {len(abl['layers'])} "
            "layers: consistent with abliteration using per-layer directions"]
    elif scope == "surgical":
        label, reasons = "surgical", [f"{frac_w:.4%} of weights in {len(changed)} tensor(s)"]
    elif lr_abl is not None:
        label, reasons = "low_rank_ablation", [
            f"{'apart from far smaller changes, ' if lr_abl['smaller_changes'] else ''}only matrices that write "
            f"to the residual stream changed, by rank <= {ABLATION_RANK} edits across "
            f"{len(lr_abl['layers'])} layers, and {lr_abl['shrinking']} of {lr_abl['writers']} reduce what the matrix "
            "writes along the edited direction: consistent with arbitrary-rank ablation (as Heretic does); a small LoRA "
            "trained on these matrices alone can look alike"]
    elif mats and sum(_is_low_rank(v) for v in mats) >= LOW_RANK_SHARE * len(mats):
        label, reasons = "low_rank", ["deltas are low rank with a spectral cliff (LoRA merge or rank-k edits)"]
    else:
        label, reasons = "dense_finetune", ["dense, full-rank deltas across tensors"]
    if dtype_changed and label != "precision_change":
        reasons.append(f"stored dtype also changed on {len(dtype_changed)} tensor(s)")
    n_bad = sum(1 for v in tensors.values() if v.get("nan_inf_a") or v.get("nan_inf_b"))
    if n_bad:
        reasons.append(f"NaN/Inf present in {n_bad} tensor(s): check these weights before trusting the label")
    if label in ("incomparable", "structural"):
        scope = "n/a"
    structures: dict[str, int] = {}
    for v in changed.values():
        structures[v.get("structure", "?")] = structures.get(v.get("structure", "?"), 0) + 1
    e_ranks = [v["energy_rank"] for v in mats if isinstance(v.get("energy_rank"), int)]
    n_ranks = [v["numeric_rank"] for v in mats if isinstance(v.get("numeric_rank"), int)]
    return {"label": label, "scope": scope, "reasons": reasons, "weights_changed": weights_changed,
            "weights_changed_pct": round(100 * frac_w, 6), "tensors_changed": len(changed),
            "tensors_compared": n_tensors, "layers_touched": layers, "structures": structures,
            "max_energy_rank": max(e_ranks) if e_ranks else None,
            "max_numeric_rank": max(n_ranks) if n_ranks else None,
            "median_relative_change": rel, "dtype_changes": dtype_changes,
            "missing": len(missing), "extra": len(extra), "reshaped": len(reshaped),
            "nan_inf_tensors": sum(1 for v in tensors.values() if v.get("nan_inf_a") or v.get("nan_inf_b")),
            # v0.30.0: only when the pattern is found (earlier documents, e.g. mll-modify's pinned job output, unchanged)
            **({"direction_ablation": abl} if abl is not None else {}),
            **({"low_rank_ablation": lr_abl} if label == "low_rank_ablation" else {})}


def diff(a: str | Path, b: str | Path, block_bytes: int = 64 << 20) -> dict:
    ia = open_index(a)
    try:
        ib = open_index(b)
    except BaseException:
        _close(ia)
        raise
    try:
        return _diff(ia, ib, a, b, block_bytes)
    finally:
        _close(ia, ib)


def _diff(ia, ib, a, b, block_bytes: int) -> dict:
    na, nb = set(ia.names()), set(ib.names())
    shared = sorted(na & nb)
    reshaped = [n for n in shared if ia.shape(n) != ib.shape(n)]
    comparable = [n for n in shared if n not in reshaped]
    tensors = {n: diff_tensor(ia, ib, n, block_bytes) for n in comparable}
    summary = classify(tensors, sum(ia.numel(n) for n in comparable), len(comparable),
                       sorted(na - nb), sorted(nb - na), reshaped)
    for v in tensors.values():                     # v0.30.0 (M6): the internal vectors never leave diff
        for k in [k for k in v if k.startswith("_")]:
            del v[k]
    sa, sb = _source(ia), _source(ib)
    return {"a": str(a), "b": str(b), "format_a": sa["format"], "format_b": sb["format"],
            "skipped_a": sa["skipped"], "skipped_b": sb["skipped"], "summary": summary, "tensors": tensors,
            "missing": sorted(na - nb), "extra": sorted(nb - na), "reshaped": reshaped,
            "thresholds": {"surgical_weights": SURGICAL_WEIGHTS, "surgical_tensors": SURGICAL_TENSORS,
                           "global_tensors": GLOBAL_TENSORS, "sparse_share": SPARSE_SHARE, "energy": ENERGY,
                           "rank_cap": RANK_CAP, "gap": GAP, "precision_rel": PRECISION_REL, "precision_flat": PRECISION_FLAT,
                           "ablation_share": ABLATION_SHARE, "ablation_min_layers": ABLATION_MIN_LAYERS,
                           "ablation_cos": ABLATION_COS, "ablation_energy": ABLATION_ENERGY,
                           "ablation_negligible": ABLATION_NEGLIGIBLE, "ablation_rank": ABLATION_RANK,
                           "ablation_lr_writers": ABLATION_LR_WRITERS, "ablation_lr_layers": ABLATION_LR_LAYERS,
                           "ablation_shrink": ABLATION_SHRINK}}
