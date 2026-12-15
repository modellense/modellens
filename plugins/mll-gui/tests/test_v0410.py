# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.41.0 (core): one endpoint per base URL in the catalogue's duplicate sets, the saved
counts and Saved endpoints; Probe all's summary carries the hosts and duplicates; no "Show as table" left. Nothing is sent."""
from __future__ import annotations

from pathlib import Path

import modellens.plugin_api as plugin_api
from mll_gui import reads

STATIC = Path(__file__).resolve().parents[1] / "mll_gui" / "static"
BASE = "https://llm.example-corp.test/v1"


def row(mid, loc, hint=None, created="2026-12-01"):
    return {"model_id": mid, "kind": "endpoint", "location": loc, "model_hint": hint, "created_at": created,
            "parent_model_id": None, "lineage_refs": (), "fields": 1}


def test_at3_a_chat_url_and_its_base_are_one_set():
    sets = reads.duplicate_sets([row("a" * 12, BASE), row("b" * 12, "https://llm.example-corp.test:443/v1/chat/completions"),
                                 row("c" * 12, "https://proxy.example-corp.test/v1/messages"),
                                 row("d" * 12, "https://proxy.example-corp.test/v1/")])
    assert sorted(sorted(s["members"]) for s in sets) == [["a" * 12, "b" * 12], ["c" * 12, "d" * 12]]


def test_at3_other_models_and_paths_stay_apart():
    sets = reads.duplicate_sets([row("a" * 12, BASE, "m1"), row("b" * 12, BASE + "/chat/completions", "m2"),
                                 row("c" * 12, BASE + "/responses"), row("d" * 12, BASE)])
    assert sets == []


def test_at3_older_core_keeps_the_norm_url_rule(monkeypatch):
    monkeypatch.delattr(plugin_api, "endpoint_base_key")
    assert reads.endpoint_key(BASE + "/chat/completions") == plugin_api.location_key(BASE + "/chat/completions")
    sets = reads.duplicate_sets([row("a" * 12, BASE), row("b" * 12, "https://LLM.example-corp.test:443/v1/")])
    assert len(sets) == 1


def test_at3_saved_rows_and_suggestions_share_one_key():
    class Store:
        def list(self):
            return [{"id": "a" * 12, "kind": "endpoint", "location": BASE + "/chat/completions"},
                    {"id": "b" * 12, "kind": "endpoint", "location": BASE}]

        def get(self, _pid):
            return None
    import threading
    counts, saved = reads.saved_endpoint_rows(Store(), threading.Lock(), [])
    assert counts == {BASE: 2}
    assert [(r["location_key"], r["saved"]) for r in saved] == [(BASE, 2)]
    # work check 2026-12-15: the row shows (and Save writes) the base, never the chat URL that was listed first
    assert saved[0]["location"] == BASE


def test_at3_a_row_with_only_a_chat_url_shows_its_base():
    class Store:
        def list(self):
            return [{"id": "a" * 12, "kind": "endpoint", "location": BASE + "/chat/completions"}]

        def get(self, _pid):
            return None
    import threading
    _c, saved = reads.saved_endpoint_rows(Store(), threading.Lock(), [])
    assert [r["location"] for r in saved] == [BASE]


def test_at6_no_show_as_table_and_the_bar_reaches_three_sections():   # 0.42.0: sub-tabs (were jumps)
    eps = (STATIC / "endpoints.js").read_text(encoding="utf-8")
    assert "Show as table\" })" not in eps and '"Table view"' in eps
    assert 'id: "ep-nav", class: "sub-nav"' in eps
    for key in ("stats", "list", "saved"):
        assert f'["{key}",' in eps
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".sub-nav { position: sticky;" in css
