# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.31.0 (plan): the model reply carries `verdicts` from
`plugin_api.profile_verdicts` (core 0.50.0); an older core without the accessor gets no key and no error. The page side
is in tests/js/v0310.test.js."""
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


def seed(lens):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    ev = [Evidence(field="identity.name", value="gpt-4o", confidence=0.9, source="endpoint:response.model"),
          Evidence(field="deployment.reply_models", value={"replies": 3, "models": [
              {"model": "qwen2.5-72b-instruct", "provider": None, "count": 3}]}, confidence=0.8, source="measure:replies"),
          Evidence(field="deployment.auth", value="public listing", confidence=0.9, source="keyless:auth")]
    return lens.store.save(build_profile(Target(kind="endpoint", location="https://api.example.com/v1",
                                                model_hint="gpt-4o", api_style="openai"), ev))


def test_at8_model_reply_carries_verdicts(served, lens):
    app, rec, c = served
    p = seed(lens)
    st, doc = c.jget(f"/api/model/{p.id}")
    assert st == 200
    v = doc["verdicts"]
    assert set(v) == {"answering", "exposure"}
    assert v["answering"]["state"] == "differs" and v["answering"]["label"] == "differs on reply"
    assert v["exposure"]["listing"] == "open"


def test_at8_a_profile_with_nothing_stored_has_null_verdicts(served, lens):
    from modellens.plugin_api import Target
    from modellens.refine import build_profile
    app, rec, c = served
    p = lens.store.save(build_profile(Target(kind="file", location="/models/x"), []))
    st, doc = c.jget(f"/api/model/{p.id}")
    assert st == 200 and doc["verdicts"] == {"answering": None, "exposure": None}


def test_at8_an_older_core_without_the_accessor_has_no_key_and_no_error(served, lens, monkeypatch):
    import modellens.plugin_api as plugin_api
    monkeypatch.delattr(plugin_api, "profile_verdicts")
    app, rec, c = served
    p = seed(lens)
    st, doc = c.jget(f"/api/model/{p.id}")
    assert st == 200 and "verdicts" not in doc


def test_at8_no_new_script_and_no_inner_html():
    from mll_gui import server
    assert "verdict.js" not in server.SCRIPTS                 # the lines live in endpoints.js (already allow-listed)
    js = (STATIC / "endpoints.js").read_text()
    assert "verdictLines" in js
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML", js)


def test_requires_modellens_0_50_0_or_later():
    assert '"modellens>=0.54.0"' in (ROOT / "pyproject.toml").read_text()   # 0.35.0
