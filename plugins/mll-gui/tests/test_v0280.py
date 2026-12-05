# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.28.0 (plan with its revisions, lite): the server parts.
AT5 `/api/model/<id>/host` adds `service_mismatch` (the W2 rule, one function `flows.w2_mismatch` shared with the plan
warning); AT7 `display_label` ("public listing") on the catalogue row and the model reply. The page side is in
tests/js/v0280.test.js."""
from __future__ import annotations

import inspect
import os
from pathlib import Path

import pytest
import yaml

import gfix
from test_v0150 import write_host

ZAI = "https://api.z.ai/api/anthropic"
OTHER = "https://api.example.com/v1"


def home() -> Path:
    return Path(os.environ["MODELLENS_HOME"])


def user_endpoints():
    home().mkdir(parents=True, exist_ok=True)
    doc = {"version": 1, "endpoints": [{"name": "exapi", "base_url": OTHER, "api_style": "openai", "auth": "bearer",
                                        "region": "US"}]}
    (home() / "endpoints.yaml").write_text(yaml.safe_dump(doc))


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def seed_service(lens, base, model, *, service=None, rules=()):
    """An endpoint profile with keyless signatures (as `probe --no-key` stores them) and, optionally, a stored
    deployment.service from a keyed service rule (no keyless signature)."""
    p = gfix.seed_keyless(lens, base, model, rules=rules)
    if service is not None:
        from modellens.plugin_api import Evidence
        from modellens.refine import build_profile
        q = build_profile(p.target, list(p.evidence) + [Evidence(field="deployment.service", value=service,
                                                                  confidence=0.95, source="sigprobe:openai-error-shape")])
        q.id, q.created_at = p.id, p.created_at
        p = lens.store.save(q)
    return p


# ---------------------------------------------------------------- AT5 W2 on the host reply
def test_at5_w2_mismatch_is_the_warnings_function():
    from mll_gui import flows
    known = {"name": "exapi", "base_url": OTHER}
    assert flows.w2_mismatch(["nokey-deepseek"], OTHER, known) is True
    assert flows.w2_mismatch(["nokey-zhipu"], "https://api.z.ai/api/anthropic", {"name": "zai-anth"}) is False
    assert flows.w2_mismatch([], OTHER, known) is False                    # no keyless signature: never
    src = inspect.getsource(flows.Flows._warnings)
    assert "w2_mismatch(" in src and "service_matches(" not in src        # one rule for the warning and the badge


def test_at5_service_mismatch_after_host_details(served, lens):
    app, rec, c = served
    user_endpoints()
    p = seed_service(lens, OTHER, "m", rules=["nokey-deepseek"])
    st, d = c.jget(f"/api/model/{p.id}/host")
    assert st == 200 and d["reason"] == "not looked up" and "service_mismatch" not in d     # known only with host details
    write_host()
    st, d = c.jget(f"/api/model/{p.id}/host")
    assert st == 200 and d["available"] is True
    assert d["service_mismatch"] == {"service": "service of nokey-deepseek", "endpoint": "exapi"}
    for k in ("available", "model_id", "location", "doc"):                # existing keys unchanged
        assert k in d
    assert rec.captures == [] and rec.started == []                       # in process: no subprocess


def test_at5_no_badge_for_a_generic_service_without_signatures(served, lens):
    app, rec, c = served
    user_endpoints()
    write_host()
    p = seed_service(lens, OTHER, "m", service="OpenAI-style API")
    st, d = c.jget(f"/api/model/{p.id}/host")
    assert st == 200 and d["available"] is True and "service_mismatch" not in d


def test_at5_no_badge_when_the_rule_names_this_endpoint_or_no_known_endpoint(served, lens):
    app, rec, c = served
    user_endpoints()
    write_host()
    p = seed_service(lens, OTHER + "/", "m", rules=["nokey-exapi"])       # exact base URL (one trailing slash)
    st, d = c.jget(f"/api/model/{p.id}/host")
    assert st == 200 and "service_mismatch" not in d
    q = seed_service(lens, "https://api.example.com/other", "m", rules=["nokey-deepseek"])   # host matches, base does not
    st, d = c.jget(f"/api/model/{q.id}/host")
    assert st == 200 and "service_mismatch" not in d


def test_at5_never_for_file_models(served, lens):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    app, rec, c = served
    p = lens.store.save(build_profile(Target(kind="file", location="/models/x"),
                                      [Evidence(field="identity.family", value="llama", confidence=0.5, source="user")]))
    st, d = c.jget(f"/api/model/{p.id}/host")
    assert st == 200 and d == {"available": False, "reason": "file profile", "model_id": p.id}


# ---------------------------------------------------------------- AT7 the "public listing" display label
def _public_auth():
    """deployment.auth as the core writes it from a keyless 200 listing reply (endpoint.auth_from_reply)."""
    from modellens.plugin_api import endpoint
    value, _conf = endpoint.auth_from_reply(200, {}, {"data": [{"id": "a/b"}]})
    assert value == endpoint.AUTH_VALUES[0] == "public listing"
    return value


def _row(c, pid):
    st, cat = c.jget("/api/catalogue")
    assert st == 200
    return next(m for m in cat["models"] if m["model_id"] == pid)


def test_at7_display_label_only_for_an_unnamed_public_listing(served, lens):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    app, rec, c = served
    pub = gfix.seed_keyless(lens, "https://open.example.com/v1", None, auth=_public_auth())
    assert lens.store.get(pub.id).get("deployment.auth") == "public listing"
    bearer = gfix.seed_keyless(lens, "https://closed.example.com/v1", None, auth="required (bearer)")
    hinted = gfix.seed_keyless(lens, "https://hint.example.com/v1", "some/model", auth=_public_auth())
    named = build_profile(Target(kind="endpoint", location="https://named.example.com/v1", api_style="openai"),
                          [Evidence(field="deployment.auth", value=_public_auth(), confidence=0.9, source="keyless:auth"),
                           Evidence(field="identity.name", value="gpt-x", confidence=0.9, source="user")])
    named = lens.store.save(named)
    f = lens.store.save(build_profile(Target(kind="file", location="/models/y"),
                                      [Evidence(field="deployment.auth", value="public listing", confidence=0.9,
                                                source="user")]))
    assert _row(c, pub.id)["display_label"] == "public listing"
    assert c.jget(f"/api/model/{pub.id}")[1]["display_label"] == "public listing"
    for p in (bearer, hinted, named, f):
        assert "display_label" not in _row(c, p.id), p.id
        assert "display_label" not in c.jget(f"/api/model/{p.id}")[1], p.id


def test_at7_label_follows_a_save(served, lens):
    from modellens.plugin_api import Evidence
    from modellens.refine import build_profile
    app, rec, c = served
    pub = gfix.seed_keyless(lens, "https://open.example.com/v1", None, auth=_public_auth())
    assert _row(c, pub.id)["display_label"] == "public listing"
    q = build_profile(pub.target, list(pub.evidence) + [Evidence(field="identity.name", value="named-now",
                                                                  confidence=0.9, source="user")])
    q.id, q.created_at = pub.id, pub.created_at
    lens.store.save(q)
    assert "display_label" not in _row(c, pub.id)                          # cached per updated_at: a save drops it
