# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.30.0: the world asset's generator on a synthetic
GeoJSON (AT2; the real `--check` runs in the field trial, AT3) and the shipping of world.js (AT7). AT1, AT4, AT5, AT8
are node tests (tests/js/v0300.test.js); AT6 is in test_theme.py (MAP_TOKENS)."""
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from mll_gui import server

ROOT = Path(__file__).resolve().parents[3]
STATIC = Path(__file__).resolve().parent.parent / "mll_gui" / "static"
GEN = ROOT / "scripts" / "make_world_asset.py"
RECORDED = "6866c877d39cba9c357620878839b336d569f8c662d3cfab4cb1dbe2d39c977f"   # the download record of 2026-12-05


def gen():
    spec = importlib.util.spec_from_file_location("make_world_asset", GEN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def square(x0, y0, w):
    return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + w], [x0, y0 + w], [x0, y0]]


def feature(cc, name, geom):
    return {"type": "Feature", "properties": {"ISO_A2_EH": cc, "ISO_A2": "-99", "NAME": name}, "geometry": geom}


SYNTH = {"type": "FeatureCollection", "features": [
    feature("BB", "Bee", {"type": "Polygon", "coordinates": [square(10, 10, 20)]}),
    feature("AA", "Aé", {"type": "Polygon", "coordinates": [square(-40, -20, 30)]}),
    feature("-99", "Nowhere", {"type": "Polygon", "coordinates": [square(50, 50, 5)]}),
    feature("AQ", "Antarctica", {"type": "Polygon", "coordinates": [square(-180, -90, 360)]}),
    feature("MM", "Multi", {"type": "MultiPolygon", "coordinates": [[square(100, 0, 10)], [square(120, 0, 10)],
                                                                     [square(140, 0, 0.001)]]}),   # tiny: dropped
    feature("EX", "Edge", {"type": "Polygon", "coordinates": [[[170, 0], [185, 0], [185, 10], [170, 10], [170, 0]]]}),
]}


@pytest.fixture()
def synth(tmp_path):
    d = tmp_path / "ne"
    d.mkdir()
    p = d / "ne_110m_admin_0_countries.geojson"
    p.write_text(json.dumps(SYNTH))
    return p


def world_of(js):
    m = re.search(r"\.WORLD = (\{.*\});\n", js, re.S)
    return json.loads(m.group(1))


def test_at2_constants_and_projection():
    g = gen()
    assert g.SOURCE_SHA256 == RECORDED
    assert (g.A1, g.A2, g.A3, g.A4) == (1.340264, -0.081106, 0.000893, 0.003796)    # Savric et al. 2018
    assert "Equal Earth" in GEN.read_text() and "2018" in GEN.read_text()
    x, y = g.project(0.0, 0.0)
    assert (x, y) == (500.0, 243.5)                                               # the viewBox centre
    assert g.project(180.0, 0.0)[0] == pytest.approx(1000.0)
    assert 0.0 <= g.project(0.0, 90.0)[1] < 1.0 and 486.0 < g.project(0.0, -90.0)[1] <= 487.0
    assert g.project(200.0, 0.0)[0] == 1000.0 and g.project(-200.0, 0.0)[0] == 0.0  # clamped inside the viewBox


def test_at2_build_is_deterministic_and_shaped(synth, tmp_path):
    g = gen()
    sha = hashlib.sha256(synth.read_bytes()).hexdigest()
    out1, out2 = tmp_path / "a.js", tmp_path / "b.js"
    env = {"MODELLENS_NATURALEARTH_DIR": str(synth.parent)}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        assert g.main(["--out", str(out1)], expect_sha256=sha) == 0
        assert g.main(["--out", str(out2)], expect_sha256=sha) == 0
        assert g.main(["--out", str(out1), "--check"], expect_sha256=sha) == 0
        out2.write_text(out2.read_text() + " ")
        assert g.main(["--out", str(out2), "--check"], expect_sha256=sha) == 1
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    js = out1.read_text()
    assert js.isascii() and "\\u00e9" in js                                      # names escaped through json.dumps
    w = world_of(js)
    assert w["version"] == 1 and w["projection"] == "Equal Earth" and w["viewBox"] == "0 0 1000 487"
    assert w["source_sha256"] == sha
    assert [c["cc"] for c in w["countries"]] == ["AA", "BB", "EX", "MM"]          # sorted; -99 and AQ left out
    assert w["left_out"] == ["Antarctica", "Nowhere"]
    by = {c["cc"]: c["d"] for c in w["countries"]}
    for d in by.values():
        assert re.fullmatch(r"M[MLZ0-9 .\-]+", d), d
        assert d.endswith("Z")
    assert by["MM"].count("M") == 2                                              # MultiPolygon: one subpath each, tiny ring dropped
    assert by["BB"].count("M") == 1
    # review n3: the closing point is not repeated before Z
    for d in by.values():
        for sub in d.split("M")[1:]:
            pts = re.findall(r"-?\d+(?:\.\d)?", sub)
            pairs = list(zip(pts[0::2], pts[1::2]))
            assert pairs[0] != pairs[-1] and len(pairs) >= 3, sub
    nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", "".join(by.values()))]
    assert all(0.0 <= v <= 1000.0 for v in nums)
    assert all(re.fullmatch(r"\d+(\.\d)?", v) for v in re.findall(r"[\d.]+", "".join(by.values())))   # rounded to 0.1
    assert max(float(v) for v in re.findall(r"[\d.]+", by["EX"])) == 1000.0       # 185° clamped to the edge


def test_at2_wrong_sha256_refused_and_nothing_written(synth, tmp_path):
    out = tmp_path / "world.js"
    env = {k: v for k, v in os.environ.items() if k != "MODELLENS_DB"}
    env["MODELLENS_NATURALEARTH_DIR"] = str(synth.parent)
    r = subprocess.run([sys.executable, str(GEN), "--out", str(out)], capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 2, r.stdout + r.stderr
    assert not out.exists()
    assert "sha256" in r.stderr
    r = subprocess.run([sys.executable, str(GEN), "--out", str(out)], capture_output=True, text=True, timeout=60,
                       env={**env, "MODELLENS_NATURALEARTH_DIR": str(tmp_path / "absent")})
    assert r.returncode == 2 and not out.exists()


def test_at2_generator_never_fetches():
    src = GEN.read_text()
    for word in ("urllib", "http.client", "requests", "socket", "subprocess"):
        assert word not in src, word


# ---------------------------------------------------------------------------------------------- AT7 shipping
def test_at7_world_js_in_scripts_and_served(gui):
    assert "world.js" in server.SCRIPTS
    assert server.SCRIPTS.index("world.js") < server.SCRIPTS.index("endpoints.js")
    st, hs, body = gui.get("/world.js")
    assert st == 200 and body == (STATIC / "world.js").read_bytes()
    assert hs["content-type"] == "text/javascript; charset=utf-8"


def test_at7_notices_readme_and_changelog():
    notices = (ROOT / "THIRD_PARTY_NOTICES").read_text()
    assert "Natural Earth" in notices and "v5.1.2" in notices
    assert "plugins/mll-gui/mll_gui/static/world.js" in notices and "scripts/make_world_asset.py" in notices
    assert RECORDED in notices
    head = notices.split("Format of an entry:")[0]
    assert "Natural Earth" in head                                               # the "Vendored files" summary line
    assert hashlib.sha256((STATIC / "world.js").read_bytes()).hexdigest() in notices
    # README/CHANGELOG credits are checked by eye (the community edition writes its own copies)
    js = (STATIC / "world.js").read_text()
    assert "SPDX-License-Identifier: LicenseRef-PublicDomain" in js[:300]   # the community build adds no other header (review M1)
    assert "(plan " not in js[:600]
