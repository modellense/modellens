# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.38.0 (core): GET /api/reads/opaque rows equal the stored fields; the catalogue and model
replies flag opaque files; an older core without `plugin_api.opaque_row` gives {"available": false}. Made-up files only."""
import hashlib
import os

import pytest

import gfix
from modellens import plugin_api


@pytest.fixture
def scanned(lens, tmp_path):
    root = tmp_path / "app" / "models"
    (root / "a").mkdir(parents=True)
    data = {"a/face.bytenn": b"BM\x00\x04" + os.urandom(20 * 1024), "a/seg.model": bytes(range(256)) * 80}
    for rel, b in data.items():
        (root / rel).write_bytes(b)
    (root / "a" / "model_meta.json").write_text('{"models": [{"file": "face.bytenn", "model_name": "Face tracker"}]}')
    lens.scan(str(root))
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield lens, client, root, data, rec
    gfix.stop(srv)


def test_rows_equal_the_stored_fields_and_nothing_runs(scanned):
    lens, c, root, data, rec = scanned
    st, d = c.jget("/api/reads/opaque")
    assert st == 200, d
    assert d["available"] is True
    by = {os.path.basename(r["location"]): r for r in d["rows"]}
    assert set(by) == {"face.bytenn", "seg.model"}
    for name, r in by.items():
        b = data["a/" + name]
        p = lens.store.get(r["id"])
        assert r["sha256"] == hashlib.sha256(b).hexdigest() == p.get("file.sha256")
        assert r["size_bytes"] == len(b) == p.get("file.size_bytes")
        assert r["format"] == p.get("architecture.format") and r["entropy"] == p.get("file.entropy")
        assert r["folder"] == str(root / "a")
    assert by["face.bytenn"]["format"] == "ByteNN v4" and by["face.bytenn"]["entropy"] == "high"
    assert by["face.bytenn"]["name"] == "Face tracker" and by["face.bytenn"]["name_from_manifest"] is True
    assert by["seg.model"]["name"] == "seg.model" and by["seg.model"]["name_from_manifest"] is False
    assert rec.captures == [] and rec.started == []
    st, _ = c.jget("/api/reads/opaque?x=1")
    assert st == 400


def test_catalogue_and_model_flag_opaque_files(scanned):
    _, c, *_ = scanned
    st, cat = c.jget("/api/catalogue")
    assert st == 200
    files = [m for m in cat["models"] if m["kind"] == "file"]
    assert files and all(m.get("opaque") is True and "opaque" in m.get("badges", []) for m in files)
    labels = {m.get("display_label") for m in files}          # a nameless opaque file shows its file name
    assert "seg.model" in labels and "face.bytenn" not in labels
    st, m = c.jget("/api/model/" + files[0]["model_id"])
    assert st == 200 and m["opaque"] is True
    by = {f["field"]: f for f in m["fields"]}
    for f in ("file.opaque", "file.size_bytes", "file.sha256", "file.entropy"):     # measured: no inline edit
        assert by[f]["editable"] is False and "scan again" in by[f]["locked"], f
    assert by["architecture.format"]["editable"] is True


def test_an_older_core_says_so(scanned, monkeypatch):
    _, c, *_ = scanned
    monkeypatch.delattr(plugin_api, "opaque_row")
    st, d = c.jget("/api/reads/opaque")
    assert st == 200 and d == {"available": False, "rows": []}


def test_the_new_script_is_served_and_listed():
    from mll_gui import server
    assert "opaque.js" in server.SCRIPTS
    html = (server.STATIC / "index.html").read_text()
    assert '<script src="/opaque.js" defer></script>' in html
