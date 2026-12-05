# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Build mll-gui's world map asset from Natural Earth's 1:110m admin-0 countries (dev only, mll-gui 0.30.0).

    uv run python scripts/make_world_asset.py [--check] [--out FILE]

Reads `ne_110m_admin_0_countries.geojson` from `$MODELLENS_NATURALEARTH_DIR` (default `~/.cache/mll-naturalearth/`, the
owner-approved download of 2026-12-05; never fetched by this script) and refuses it unless its SHA-256 equals
SOURCE_SHA256. Per feature: the code `ISO_A2_EH` (blank or `-99` left out, by name), the name `NAME`, every ring
projected with Equal Earth, scaled to the viewBox `0 0 1000 487`, simplified (Douglas-Peucker, 0.6 units), rounded to
0.1, the closing point dropped (`Z` closes the ring), rings with fewer than three points dropped. Antarctica (`AQ`) is
left out: no endpoint can be there. Writes `plugins/mll-gui/mll_gui/static/world.js` (deterministic); `--check` compares
the bytes with that file instead (exit 1 on a difference). Exit 2 on a missing or different source file.

Equal Earth: Bojan Savric, Tom Patterson and Bernhard Jenny, "The Equal Earth map projection", International Journal of
Geographical Information Science 33(3), 2019 (published online 2018), doi:10.1080/13658816.2018.1504949. Natural Earth is
public domain (naturalearthdata.com); credited in THIRD_PARTY_NOTICES and the READMEs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "plugins" / "mll-gui" / "mll_gui" / "static" / "world.js"
FILE = "ne_110m_admin_0_countries.geojson"
SOURCE_SHA256 = "6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f"
SOURCE = "Natural Earth 1:110m Cultural Vectors, admin 0 countries, v5.1.2; public domain"

# Equal Earth's four published polynomial constants (Savric, Patterson, Jenny 2018)
A1, A2, A3, A4 = 1.340264, -0.081106, 0.000893, 0.003796
M = math.sqrt(3) / 2
WIDTH, HEIGHT = 1000, 487
EPSILON = 0.6                      # Douglas-Peucker tolerance in viewBox units
LEFT_OUT_CODES = {"AQ"}


def _raw(lam: float, phi: float) -> tuple[float, float]:
    theta = math.asin(M * math.sin(phi))
    t2 = theta * theta
    t6 = t2 * t2 * t2
    x = lam * math.cos(theta) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)))
    y = theta * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
    return x, y


XMAX = _raw(math.pi, 0.0)[0]
SCALE = (WIDTH / 2) / XMAX


def project(lon: float, lat: float) -> tuple[float, float]:
    """Degrees → viewBox units: (0, 0) at the centre, x clamped to [0, WIDTH], y to [0, HEIGHT]."""
    lon = max(-180.0, min(180.0, float(lon)))
    lat = max(-90.0, min(90.0, float(lat)))
    x, y = _raw(math.radians(lon), math.radians(lat))
    px = WIDTH / 2 + x * SCALE
    py = HEIGHT / 2 - y * SCALE
    return max(0.0, min(float(WIDTH), px)), max(0.0, min(float(HEIGHT), py))


def _dist(p, a, b) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == 0 and dy == 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    return abs(dy * p[0] - dx * p[1] + b[0] * a[1] - b[1] * a[0]) / math.hypot(dx, dy)


def simplify(points: list, eps: float = EPSILON) -> list:
    """Douglas-Peucker (iterative); the first and last points are kept."""
    if len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        i, j = stack.pop()
        best, k = -1.0, -1
        for n in range(i + 1, j):
            d = _dist(points[n], points[i], points[j])
            if d > best:
                best, k = d, n
        if k >= 0 and best > eps:
            keep[k] = True
            stack.append((i, k))
            stack.append((k, j))
    return [p for p, kept in zip(points, keep) if kept]


def _num(v: float) -> str:
    s = f"{v:.1f}"
    if s.endswith(".0"):
        s = s[:-2]
    return "0" if s in ("-0", "-0.0") else s


def ring_path(ring: list) -> str:
    """One ring as `M x yL x y …Z`, or "" when fewer than three points remain."""
    pts = simplify([project(lon, lat) for lon, lat, *_ in ring])
    out = []
    for x, y in pts:
        p = (_num(x), _num(y))
        if not out or out[-1] != p:
            out.append(p)
    while len(out) > 1 and out[-1] == out[0]:          # review n3: Z closes the ring
        out.pop()
    if len(out) < 3:
        return ""
    return "M" + " ".join(out[0]) + "L" + " ".join(" ".join(p) for p in out[1:]) + "Z"


def polygons(geom: dict) -> list:
    kind = geom.get("type") if isinstance(geom, dict) else None
    if kind == "Polygon":
        return [geom["coordinates"]]
    if kind == "MultiPolygon":
        return list(geom["coordinates"])
    return []


def build(data: bytes, sha: str) -> str:
    doc = json.loads(data)
    countries, left_out = [], []
    for f in doc.get("features", []):
        props = f.get("properties") or {}
        cc = str(props.get("ISO_A2_EH") or "").strip().upper()
        name = str(props.get("NAME") or "").strip()
        if not cc or cc == "-99" or cc in LEFT_OUT_CODES or len(cc) != 2 or not cc.isalpha() or not cc.isascii():
            left_out.append(name or cc)
            continue
        d = "".join(p for poly in polygons(f.get("geometry")) for ring in poly for p in [ring_path(ring)] if p)
        if not d:
            left_out.append(name)
            continue
        countries.append({"cc": cc, "name": name, "d": d})
    countries.sort(key=lambda c: c["cc"])
    ccs = [c["cc"] for c in countries]
    if len(set(ccs)) != len(ccs):
        raise ValueError("duplicate ISO_A2_EH codes")
    head = {"version": 1, "source": SOURCE, "source_sha256": sha, "projection": "Equal Earth",
            "viewBox": f"0 0 {WIDTH} {HEIGHT}", "left_out": sorted(left_out)}
    body = json.dumps(head, ensure_ascii=True, separators=(",", ":"))[:-1]
    rows = ",\n".join(json.dumps(c, ensure_ascii=True, separators=(",", ":")) for c in countries)
    return ("// SPDX-License-Identifier: LicenseRef-PublicDomain\n"
            "// Derived from Natural Earth data (public domain); see THIRD_PARTY_NOTICES.\n"
            "// mll-gui 0.30.0: GENERATED by scripts/make_world_asset.py from Natural Earth's\n"
            "// 1:110m admin 0 countries (v5.1.2, public domain; credited in THIRD_PARTY_NOTICES). Do not edit: --check compares\n"
            "// the bytes. Equal Earth projection (Savric, Patterson, Jenny 2018), viewBox 0 0 1000 487; Antarctica is left out\n"
            "// (no endpoint can be there); countries too small for this scale (e.g. HK, MO, SG) have no shape.\n"
            "\"use strict\";\n"
            "(function (root) {\n"
            "  (root.MLL = root.MLL || {}).WORLD = " + body + ",\"countries\":[\n" + rows + "\n]};\n"
            "  if (typeof module !== \"undefined\") module.exports = root.MLL.WORLD;\n"
            "})(typeof window !== \"undefined\" ? window : globalThis);\n")


def main(argv=None, *, expect_sha256: str = SOURCE_SHA256) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with the committed file instead of writing it")
    ap.add_argument("--out", default=str(OUT), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    src = Path(os.environ.get("MODELLENS_NATURALEARTH_DIR") or Path.home() / ".cache" / "mll-naturalearth") / FILE
    try:
        data = src.read_bytes()
    except OSError as e:
        print(f"make_world_asset: cannot read {src}: {e.strerror or e}", file=sys.stderr)
        return 2
    sha = hashlib.sha256(data).hexdigest()
    if sha != expect_sha256:
        print(f"make_world_asset: {src} has sha256 {sha}, expected {expect_sha256}; nothing written", file=sys.stderr)
        return 2
    text = build(data, sha)
    out = Path(a.out)
    if a.check:
        try:
            same = out.read_bytes() == text.encode("ascii")
        except OSError:
            same = False
        print(f"make_world_asset: {out} {'matches' if same else 'differs from'} the source", file=sys.stderr)
        return 0 if same else 1
    out.write_bytes(text.encode("ascii"))
    print(f"make_world_asset: wrote {out} ({len(text)} bytes)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
