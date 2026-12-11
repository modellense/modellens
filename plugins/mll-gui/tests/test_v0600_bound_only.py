# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.60.0 (owner item 5, 2026-12-11): every GUI probe carries `--bound-keys-only`; the core then sends
MODELLENS_API_KEY to a stored target only when bound (`mll keys bind`), never by the one-target rule."""
from __future__ import annotations

import pytest

import gfix

URL = "http://scan.example.test:8080/v1"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client, lens
    gfix.stop(srv)


def plan_args(served, url):
    app, rec, c, lens = served
    rec.on_plan(gfix.plan_doc(model="m"))
    st, doc = c.jpost("/api/plan", {"path": ["probe"], "values": {"base_url": url, "model": "m"},
                                    "keyless_check": False})
    assert st in (200, 409), doc                  # 409: an unknown-host warning to tick (the plan ran)
    return [a for a in rec.captures if a[:1] == ["probe"] and "--plan-only" in a][-1]


def test_a_stored_location_gets_bound_keys_only(served):
    gfix.seed_keyless(served[3], URL, "m")
    assert "--bound-keys-only" in plan_args(served, URL)
    assert "--bound-keys-only" in plan_args(served, "HTTP://SCAN.example.test:8080/v1/")   # the same spelling key


def test_a_new_url_gets_it_too_and_the_core_decides(served):
    assert "--bound-keys-only" in plan_args(served, "https://new.example.test/v1")
