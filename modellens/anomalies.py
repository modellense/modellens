# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""How `mll inspect` presents weight anomalies (v0.13.0): a summary, repeats grouped, and a meaning per kind.

Presentation only: `forensics.inspect` decides what an anomaly is; nothing here changes, drops or reorders the
report's `anomalies`. `MEANINGS` is the one table of plain-language texts for the CLI, the shell (which runs the
CLI) and any later API. No numpy at import (tests/test_anomaly_output.py).
"""
from __future__ import annotations

import re
import textwrap
from collections import Counter

from .tensornames import kind_of, layer_of, stack_of

KIND_ORDER = ("nan_inf", "all_zero", "tensor_norm_outlier", "row_norm_outlier", "column_norm_outlier")
NEVER_GROUPED = frozenset({"nan_inf", "all_zero"})    # always listed one by one
FIRST = ("nan_inf", "all_zero")                        # always shown first, whatever the counts
GROUP_MIN = 4                                          # this many of one kind in one tensor kind collapse to a line
TOP_INDICES = 3

_VECTOR = ("At least one row or column has a much larger norm than is typical for its tensor (robust z above 10; "
           "only the most extreme is listed). Often benign: trained networks, transformers especially, tend to have a "
           "few outlier feature dimensions (in a matrix, the same index in many layers points to one; in a "
           "convolution the column index mixes channel and kernel tap), and special-token embedding rows can stand "
           "out; it can also mark a targeted edit. Layouts differ, so mll does not say whether a row is an input "
           "or an output channel. "
           "Next: compare the same index in other layers, or `mll diff <model> <original>` (`--parent` if mll knows "
           "the base model).")

MEANINGS: dict[str, str] = {
    "nan_inf": ("Some weights are NaN or infinite; outputs that use them break. Usual causes: a failed conversion or "
                "quantization (e.g. overflow to F16), a bad merge, or a diverged training run. Almost never benign "
                "in a weight. Next: re-download or re-convert, and compare file hashes with the publisher's."),
    "all_zero": ("A whole tensor is zero: it may be pruned or ablated, initialised to zero and never trained (e.g. "
                 "LoRA B matrices, gates), zero by design (some biases, masks, buffers), or a failed load or "
                 "conversion. NaN/Inf values also count as zero here (see nan_inf). Next: compare with the same "
                 "tensor in neighbouring layers, or `mll diff <model> <original>`."),
    "row_norm_outlier": _VECTOR,
    "column_norm_outlier": _VECTOR,
    "tensor_norm_outlier": ("This layer's tensor norm differs from the same tensor in the other layers (robust z "
                            "beyond ±6, which can be a few percent when layers are alike; only stacks of 8 or more "
                            "layers are compared). First and last layers often differ legitimately; otherwise it may "
                            "come from an edit, a rescaling, a merge or corruption. Next: `mll diff <model> "
                            "<original>`."),
}
SEVERAL_KINDS = "note: one cause can show as several kinds on the same tensor ({n} tensor{s} here carry more than one)"
HINT = "{n} entries are shown as {g} grouped line{s}; add --all (or --json) to list every entry"


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def layer_ranges(layers) -> str:
    """`[1, 2, 3, 5, 7, 8]` -> `1-3, 5, 7-8` (never a range that includes layers not in the list)."""
    xs = sorted(set(layers))
    out, i = [], 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[j + 1] == xs[j] + 1:
            j += 1
        out.append(str(xs[i]) if i == j else f"{xs[i]}-{xs[j]}")
        i = j + 1
    return ", ".join(out)


def _group_key(a: dict):
    """Anomalies with the same key form a group; None means "always listed alone"."""
    if a["kind"] in NEVER_GROUPED or layer_of(a["tensor"]) is None:
        return None
    z = a.get("z")
    sign = (isinstance(z, (int, float)) and z < 0) if a["kind"] == "tensor_norm_outlier" else None    # review M3: never mix signs
    return a["kind"], kind_of(a["tensor"]), sign


def _kind_order(by_kind: Counter) -> list[str]:
    rank = {k: i for i, k in enumerate(KIND_ORDER)}
    rest = sorted((k for k in by_kind if k not in FIRST), key=lambda k: (-by_kind[k], rank.get(k, len(rank)), k))
    return [k for k in FIRST if k in by_kind] + rest


def _groups(anomalies: list[dict]) -> dict:
    members: dict = {}
    for i, a in enumerate(anomalies):
        key = _group_key(a)
        if key is not None:
            members.setdefault(key, []).append(i)
    return {k: v for k, v in members.items() if len(v) >= GROUP_MIN}


def _group_record(key, rows: list[dict]) -> dict:
    zs = [r["z"] for r in rows if isinstance(r.get("z"), (int, float))]
    idx = Counter(r["index"] for r in rows if "index" in r)
    rec = {"kind": key[0], "tensor_kind": key[1], "count": len(rows),
           "layers": sorted({layer_of(r["tensor"]) for r in rows}),
           "z_min": min(zs) if zs else None, "z_max": max(zs) if zs else None}
    if idx:
        rec["indices"] = dict(sorted(idx.items(), key=lambda kv: (-kv[1], kv[0])))
    return rec


def summarize(anomalies: list[dict]) -> dict:
    by_kind = Counter(a["kind"] for a in anomalies)
    stacks: dict[str, set] = {}
    not_in_layer = 0
    for a in anomalies:
        s = stack_of(a["tensor"])
        if s is None:
            not_in_layer += 1
        else:
            stacks.setdefault(s, set()).add(layer_of(a["tensor"]))
    per_tensor = Counter()
    for t, kinds in _kinds_per_tensor(anomalies).items():
        per_tensor[t] = len(kinds)
    groups = _groups(anomalies)
    return {"total": len(anomalies),
            "tensors": len(per_tensor),
            "by_kind": {k: by_kind[k] for k in _kind_order(by_kind)},
            "layers_involved": {s: sorted(v) for s, v in stacks.items()},
            "not_in_layer": not_in_layer,
            "tensors_with_several_kinds": sum(1 for n in per_tensor.values() if n > 1),
            "groups": [_group_record(k, [anomalies[i] for i in v]) for k, v in groups.items()]}


def _kinds_per_tensor(anomalies: list[dict]) -> dict[str, set]:
    out: dict[str, set] = {}
    for a in anomalies:
        out.setdefault(a["tensor"], set()).add(a["kind"])
    return out


def _where(s: dict) -> str:
    stacks = s["layers_involved"]
    parts = []
    if len(stacks) == 1:
        ls = next(iter(stacks.values()))
        parts.append(("layer " if len(ls) == 1 else "layers ") + layer_ranges(ls))
    elif stacks:
        parts.append("; ".join(f"{name} {layer_ranges(ls)}" for name, ls in stacks.items()))
    if s["not_in_layer"]:
        parts.append("not in a layer" if not stacks else f"{s['not_in_layer']} not in a layer")
    return "; ".join(parts)


def summary_line(anomalies: list[dict]) -> str:
    s = summarize(anomalies)
    kinds = ", ".join(f"{n} {k}" for k, n in s["by_kind"].items())
    where = _where(s)
    return (f"{_plural(s['total'], 'anomaly', 'anomalies')} in {_plural(s['tensors'], 'tensor')}: {kinds}"
            + (f" ({where})" if where else ""))


def _entry_line(a: dict, kinds_of_tensor: set) -> str:
    extra = ", ".join(f"{k}={v}" for k, v in a.items() if k not in ("kind", "tensor"))
    line = f"  {a['kind']:<20} {a['tensor']}  {extra}".rstrip()
    if a["kind"] == "all_zero" and "nan_inf" in kinds_of_tensor:       # review M1
        line += "  (non-finite values are counted as zero: see nan_inf)"
    return line


def _fmt_z(z) -> str:
    return f"{z:.1f}"


def _group_line(g: dict) -> str:
    line = f"  {g['kind']:<20} ×{g['count']} in {g['tensor_kind']}  layers {layer_ranges(g['layers'])}"
    idx = list(g.get("indices", {}).items())
    if idx and idx[0][1] == 1 and len(idx) > 1:          # review F1: no index repeats, so none is "top"
        line += f"  {len(idx)} distinct indices"
    elif idx:
        line += "  index " + ", ".join(f"{i} ×{n}" for i, n in idx[:TOP_INDICES])
        if len(idx) > TOP_INDICES:
            line += f" (+{_plural(len(idx) - TOP_INDICES, 'other index', 'other indices')})"
    if g["z_min"] is not None:
        line += (f"  z {_fmt_z(g['z_min'])}" if g["z_min"] == g["z_max"]
                 else f"  z {_fmt_z(g['z_min'])} to {_fmt_z(g['z_max'])}")
    return line


def meaning_lines(kinds, width: int = 100) -> list[str]:
    """One paragraph per distinct text, labelled with every present kind that shares it, in the given order."""
    labels: dict[str, list[str]] = {}
    for k in kinds:
        if k in MEANINGS:
            labels.setdefault(MEANINGS[k], []).append(k)
    if not labels:
        return []
    out = ["What these mean:"]
    for text, ks in labels.items():
        # row and column share a text: label it in table order
        ks = sorted(ks, key=lambda k: KIND_ORDER.index(k))
        # never break inside a `command`: protect its spaces while wrapping
        para = re.sub(r"`[^`]*`", lambda m: m.group(0).replace(" ", "\0"), f"{' / '.join(ks)}: {text}")
        out += [x.replace("\0", " ") for x in textwrap.wrap(para, width=width, initial_indent="  ",
                                                             subsequent_indent="    ", break_on_hyphens=False)]
    return out


def render(anomalies: list[dict], show_all: bool = False) -> list[str]:
    """The text after the tensor table. Every anomaly is either listed or counted on a grouped line."""
    s = summarize(anomalies)
    kinds_of = _kinds_per_tensor(anomalies)
    lines = [summary_line(anomalies)]
    groups = {} if show_all else _groups(anomalies)
    first_of = {v[0]: k for k, v in groups.items()}
    grouped = {i for v in groups.values() for i in v}
    records = {k: _group_record(k, [anomalies[i] for i in v]) for k, v in groups.items()}
    for kind in s["by_kind"]:
        for i, a in enumerate(anomalies):
            if a["kind"] != kind:
                continue
            if i in first_of:
                lines.append(_group_line(records[first_of[i]]))
            elif i not in grouped:
                lines.append(_entry_line(a, kinds_of[a["tensor"]]))
    if s["tensors_with_several_kinds"]:
        n = s["tensors_with_several_kinds"]
        lines.append("  " + SEVERAL_KINDS.format(n=n, s="" if n == 1 else "s"))
    if groups:
        lines.append("  " + HINT.format(n=len(grouped), g=len(groups), s="" if len(groups) == 1 else "s"))
    m = meaning_lines(s["by_kind"])
    if m:
        lines += [""] + m
    return lines


def annotate(report: dict) -> dict:
    """A copy of an inspect report with `summary` and `meanings` added; no existing key changes (the --json
    contract)."""
    s = summarize(report["anomalies"])
    return {**report, "summary": s, "meanings": {k: MEANINGS[k] for k in s["by_kind"] if k in MEANINGS}}
