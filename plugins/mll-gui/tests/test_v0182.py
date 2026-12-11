# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.18.2 (plan): R2 Deduplicate keeps the member with the most distinct fields; R3 the
start-up line names no release; the page's locations carry no default port (a copied command re-probes the stored
base); 161 masking pinned equal to the core's; 164 a catalogue-level lineage hold."""
from __future__ import annotations

import pytest

from mll_gui import O3_WARNING
from mll_gui.jobs import mask_url_params
from mll_gui.reads import clean_location, duplicate_sets
from modellens.shell import strip_url_params
from test_v0170 import seed, served  # noqa: F401  (fixture)


def test_r2_richest_kept_even_when_older_tie_newest():
    base = {"kind": "endpoint", "location": "https://h.example/v1", "model_hint": "m", "parent_model_id": None,
            "lineage_refs": ()}
    rows = [dict(base, model_id="41a8104116d4", created_at="2026-11-28T12:56", fields=18),
            dict(base, model_id="9b25f7472a96", location="https://h.example:443/v1", created_at="2026-11-28T12:58",
                 fields=3)]
    (d,) = duplicate_sets(rows)
    assert d["kept"] == "41a8104116d4" and d["remove"] == ["9b25f7472a96"]
    assert d["fields"] == {"41a8104116d4": 18, "9b25f7472a96": 3}
    tie = [dict(r, fields=5) for r in rows]
    assert duplicate_sets(tie)[0]["kept"] == "9b25f7472a96"          # a tie: the newest created
    junk = [dict(rows[0], fields="x"), dict(rows[1], fields=True)]   # unreadable counts are 0
    assert duplicate_sets(junk)[0]["kept"] == "9b25f7472a96"


def test_r2_catalogue_counts_fields_and_holds_lineage(served, lens):  # noqa: F811
    from modellens.plugin_api import Evidence
    app, rec, c = served
    seed(lens, "aaaaaaaaaaa1", "endpoint", "https://host/v1", "m", "2026-11-01T00:00:00+00:00")
    seed(lens, "aaaaaaaaaaa2", "endpoint", "https://host:443/v1/", "m", "2026-11-05T00:00:00+00:00")
    p = lens.store.get("aaaaaaaaaaa1")
    p.evidence += [Evidence(field=f"deployment.x{i}", value=i, confidence=0.5, source="probe:x") for i in range(4)]
    lens.store.save(p)
    seed(lens, "aaaaaaaaaaa3", "endpoint", "https://other/v1", "m", parent="aaaaaaaaaaa2")    # 164: a child holds it
    st, d = c.jget("/api/catalogue")
    (s,) = d["duplicates"]
    assert s["kept"] == "aaaaaaaaaaa1" and s["held"] == ["aaaaaaaaaaa2"] and s["remove"] == []
    assert s["fields"]["aaaaaaaaaaa1"] > s["fields"]["aaaaaaaaaaa2"]


def test_r3_start_up_line_names_no_release():
    assert "(0." not in O3_WARNING and O3_WARNING.endswith("until the session ends")
    from mll_gui import o3_console
    lines = o3_console(5, color=True)
    assert lines[0] == "\x1b[1m\x1b[31mWARNING: single-user machine only\x1b[0m"      # only the heading is red
    assert all("\x1b" not in ln for ln in lines[1:]) and "127.0.0.1:5" in lines[1]
    assert o3_console(5, color=False)[0] == "WARNING: single-user machine only"


def test_o3_colour_only_on_a_terminal_without_no_color(monkeypatch):
    from mll_gui import color_ok

    class T:
        def isatty(self):
            return True
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert color_ok(T()) is True
    monkeypatch.setenv("NO_COLOR", "")
    assert color_ok(T()) is False
    monkeypatch.delenv("NO_COLOR")
    assert color_ok(type("P", (), {"isatty": lambda self: False})()) is False


@pytest.mark.parametrize("url, shown", [("https://h.example:443/v1", "https://h.example/v1"),
                                        ("https://openrouter.ai/api", "https://openrouter.ai/api"),
                                        ("http://h:80/v1", "http://h/v1"), ("http://h:8080/v1", "http://h:8080/v1"),
                                        ("https://u:p@H.example/v1?k=1#f", "https://h.example/v1"),
                                        ("http://[::1]:9/v1", "http://[::1]:9/v1")])
def test_page_locations_carry_no_default_port(url, shown):
    assert clean_location(url) == shown


@pytest.mark.parametrize("line", ['probe "https://h/v1?k=a\\" SECRET" --model x',
                                  "probe 'https://h/v1?a=it'\"'\"'s SECRET' -m x",
                                  "probe https://h/v1?a='q SECRET' -m x", "probe https://h/v1?a#b x"])
def test_161_mask_equals_the_core(line):
    assert mask_url_params(line) == strip_url_params(line) and "SECRET" not in mask_url_params(line)
