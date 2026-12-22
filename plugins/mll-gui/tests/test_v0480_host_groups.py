# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.48.0 (core C, AT4): the catalogue's host groups. Page side: tests/js/v0480.test.js."""
from __future__ import annotations

import os
import re
from pathlib import Path

import yaml

import gfix
from modellens import plugin_api
from test_v0280 import _row, served  # noqa: F401 — the fixture


def seed(lens):
    return {k: gfix.seed_keyless(lens, url, "some/model").id for k, url in {
        "router": "https://openrouter.ai/api/v1", "two": "https://api.venice.ai/api/v1", "none": "https://llm.nobody.example/v1",
        "local": "http://127.0.0.1:11434/v1"}.items()}


def test_at4_rows_and_document(served, lens):  # noqa: F811
    app, rec, c = served
    ids = seed(lens)
    doc = c.jget("/api/catalogue")[1]
    assert [g["id"] for g in doc["host_groups"]] == ["lab", "cloud", "inference", "router"] and "host_group_note" not in doc
    r = {k: _row(c, i) for k, i in ids.items()}
    assert r["router"]["host_groups"] == ["router"] and r["router"]["host_why"].startswith("OpenRouter: ")
    assert r["two"]["host_groups"] == ["inference", "router"]
    assert r["none"]["host_groups"] == [] and "host_why" not in r["none"]
    assert r["local"]["host_groups"] == ["local"] and "host_why" not in r["local"]


def test_at4_the_users_file_changes_rows_and_version(served, lens):  # noqa: F811
    app, rec, c = served
    ids = seed(lens)
    before = c.jget("/api/catalogue")[1]["version"]
    p = Path(os.environ["MODELLENS_HOME"]) / "host_groups.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump({"version": 1, "hosts": [{"name": "Nobody", "domains": ["nobody.example"], "groups": ["cloud"]}]}))
    doc = c.jget("/api/catalogue")[1]
    assert doc["version"] != before
    assert _row(c, ids["none"])["host_groups"] == ["cloud"] and "your host_groups.yaml" in _row(c, ids["none"])["host_why"]
    p.write_text("nope")
    doc = c.jget("/api/catalogue")[1]
    assert "host_groups.yaml is ignored" in doc["host_group_note"] and _row(c, ids["none"])["host_groups"] == []


def test_at4_an_older_core_has_none_of_it(served, lens, monkeypatch):  # noqa: F811
    app, rec, c = served
    ids = seed(lens)
    monkeypatch.delattr(plugin_api, "host_groups")
    doc = c.jget("/api/catalogue")[1]
    assert "host_groups" not in doc and "host_groups" not in _row(c, ids["router"])


def test_at5_the_pages_groups_are_the_cores():
    js = (Path(__file__).resolve().parents[1] / "mll_gui" / "static" / "hostgroups.js").read_text()
    core = plugin_api.host_groups([])["groups"]
    assert re.findall(r'\{ id: "(\w+)", label: "([^"]+)", short:', js) == [(g["id"], g["label"]) for g in core]
