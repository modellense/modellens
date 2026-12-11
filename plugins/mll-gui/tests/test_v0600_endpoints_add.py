# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.60.0: Saved endpoints → Save to endpoints.yaml. The read carries the core's suggestion per row;
the save is a plain local run of `mll endpoints add NAME URL --style S --auth A` (no plan: it sends nothing)."""
from __future__ import annotations

import pytest

import gfix


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def test_save_runs_endpoints_add_in_the_run_slot(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["endpoints", "add"],
                                   "values": {"name": "my-ep", "url": "https://mine.example.com/v1", "style": "openai",
                                              "auth": "bearer"}})
    assert st == 200 and doc.get("job"), doc
    assert rec.started[-1] == ["endpoints", "add", "--style=openai", "--auth=bearer", "--", "my-ep",
                               "https://mine.example.com/v1"]


def test_the_flow_owned_dry_run_is_never_taken_from_the_page(served):
    app, rec, c = served
    st, doc = c.jpost("/api/run", {"path": ["endpoints", "add"], "values": {"from_catalogue": True, "dry_run": True}})
    assert st in (400, 403) or "--dry-run" not in (rec.started[-1] if rec.started else [])


def test_analysis_idle_wait_is_accepted_and_returns_at_once_when_free(served):
    app, rec, c = served
    st, doc = c.jget("/api/analysis/watchlist?wait=0&idle=1")
    assert st == 200 and doc["state"] == "none"
