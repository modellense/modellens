# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.18.1 (row C, lite): C1 a folder holding mll's home is never choosable or scanned,
C2 duplicates hold a member named by either lineage field and group files by hint, C3 one normalised `?url=` read,
C4 an empty `?path=` is refused."""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote

import gfix
from mll_gui.reads import duplicate_sets
from test_v0170 import REFUSED, fs, home, served  # noqa: F401  (fixture)


def test_c1_folder_holding_mll_home_not_choosable_nor_scanned(served):  # noqa: F811
    app, rec, c = served
    h = home()                                    # MODELLENS_HOME lives inside its parent folder
    parent = h.parent
    sib = parent / "models-c1"
    sib.mkdir(exist_ok=True)
    (sib / "m.safetensors").write_bytes(b"x")
    st, d = fs(c, parent)
    assert st == 200 and d["choosable"] is False and "mll's own home" in (d["note"] or "")
    st, d = fs(c, sib)
    assert st == 200 and d["choosable"] is True
    st, r = c.jpost("/api/run", {"path": ["scan"], "values": {"path": str(parent)}})
    assert st == 400 and "contains mll's own home folder" in r["error"]
    assert rec.started == []
    st, r = c.jpost("/api/run", {"path": ["scan"], "values": {"path": str(sib)}})
    assert st == 200, r
    assert rec.started and rec.started[-1][:1] == ["scan"]


def test_c2_both_lineage_fields_hold_and_files_group_by_hint():
    base = {"kind": "endpoint", "location": "https://h.example/v1", "model_hint": "m"}
    rows = [dict(base, model_id="aaaaaaaaaaa1", created_at="2026-01-01", parent_model_id=None, lineage_refs=()),
            dict(base, model_id="aaaaaaaaaaa2", created_at="2026-01-02", parent_model_id=None, lineage_refs=()),
            # a merge_adapter child: parent = the adapter, base_profile = the base (two different IDs)
            {"model_id": "cccccccccccc", "kind": "file", "location": "/m/merged", "model_hint": None, "created_at": "2026-01-03",
             "parent_model_id": "ffffffffffff", "lineage_refs": ("ffffffffffff", "aaaaaaaaaaa1")}]
    (d,) = duplicate_sets(rows)
    assert d["kept"] == "aaaaaaaaaaa2" and d["held"] == ["aaaaaaaaaaa1"] and d["remove"] == []
    files = [{"model_id": "f1", "kind": "file", "location": "/m/x", "model_hint": "a", "created_at": "1"},
             {"model_id": "f2", "kind": "file", "location": "/m/x", "model_hint": "b", "created_at": "2"},
             {"model_id": "f3", "kind": "file", "location": "/m/x", "model_hint": "a", "created_at": "3"}]
    (fd,) = duplicate_sets(files)
    assert sorted(fd["members"]) == ["f1", "f3"]


def test_c3_two_spellings_one_read(served, monkeypatch):  # noqa: F811
    from mll_gui import server
    from test_v0150 import write_host
    app, rec, c = served
    home()
    write_host()
    seen = []
    real = server.plugin_api.host_details_status   # 0.20.4: the server reads through host_details_status
    monkeypatch.setattr(server.plugin_api, "host_details_status", lambda u: seen.append(u) or real(u))
    for u in ("https://api.example.com/v1", "HTTPS://API.example.com:443/v1/"):
        st, d = c.jget("/api/endpoint-host?url=" + quote(u, safe=""))
        assert st == 200 and d["doc"]["host"] == "api.example.com"
    assert len(seen) == 1 and seen[0] == "https://api.example.com/v1"


def test_c4_empty_path_refused_absent_path_lists_home(served):  # noqa: F811
    app, rec, c = served
    st, d = c.jget("/api/fs?path=")
    assert st == 400 and d["error"] == REFUSED
    st, d = fs(c)
    assert st == 200 and d["path"] == os.path.realpath(os.path.expanduser("~"))
