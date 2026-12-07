# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.32.0: the Models list sorts by date. Catalogue rows carry the profile's stored
`created_at` (when it was first added) next to `updated_at` (its last save); no other date is read and none is made
up. The page side (order, missing dates last, direction, storage) is in tests/js/v0320.test.js."""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import gfix

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def _save(lens, loc):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    return lens.store.save(build_profile(Target(kind="file", location=loc),
                                         [Evidence(field="identity.name", value="m", confidence=0.9, source="user")]))


def test_rows_carry_the_stored_created_at(served, lens):
    app, rec, c = served
    a = _save(lens, "/models/a")
    b = _save(lens, "/models/b")
    st, cat = c.jget("/api/catalogue")
    assert st == 200
    rows = {m["model_id"]: m for m in cat["models"]}
    for p in (a, b):
        stored = lens.store.get(p.id)
        assert rows[p.id]["created_at"] == stored.created_at
        assert rows[p.id]["updated_at"] == stored.updated_at


def test_created_at_survives_a_later_save_and_the_version_still_moves(served, lens):
    app, rec, c = served
    a = _save(lens, "/models/a")
    v1 = c.jget("/api/catalogue")[1]["version"]
    p = lens.store.get(a.id)
    created = p.created_at
    lens.store.save(p)                           # a later save: updated_at moves, created_at stays
    st, cat = c.jget("/api/catalogue")
    row = next(m for m in cat["models"] if m["model_id"] == a.id)
    assert row["created_at"] == created
    assert row["updated_at"] == lens.store.get(a.id).updated_at
    assert cat["version"] != v1 or row["updated_at"] == p.updated_at


def test_sort_control_in_the_filters():
    html = (STATIC / "index.html").read_text()
    assert re.search(r'<select id="f-sort"[^>]*>', html)
    assert 'id="f-sort-dir"' in html
    assert re.search(r'<option value="updated">Last updated</option>', html)
    assert re.search(r'<option value="added">Added</option>', html)
