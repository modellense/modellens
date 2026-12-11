# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.35.0 (core 0.54.0 train; plan GUI side): the catalogue's
special categories from `plugin_api.special_categories` (the core's one rule set, with reasons; the old rule on an older
core), `nokey_listing`; `inputs` from `plugin_api.profile_inputs` on catalogue rows and the model reply (capability
check); the Endpoints read's `saved` counts by `location_key` and the "Saved endpoints" no endpoints.yaml names;
`drift --no-chat-check` refused (it goes only with `--every`, which the GUI refuses). The page side is in
tests/js/v0350.test.js."""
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


def _save(lens, location, model=None, ev=(), style="openai", kind="endpoint"):
    from modellens.plugin_api import Target
    from modellens.refine import build_profile
    return lens.store.save(build_profile(Target(kind=kind, location=location, model_hint=model,
                                                api_style=style if kind == "endpoint" else None), list(ev)))


def _ev(field, value, source, conf=0.9):
    from modellens.plugin_api import Evidence
    return Evidence(field=field, value=value, confidence=conf, source=source)


def _keyless_answered(at="2026-12-08T10:00:00Z"):
    return _ev("deployment.keyless_chat", {"outcome": "answered", "status": 200, "at": at, "served": None,
                                            "cost_zero": False}, "keyless:chat")


def _row(c, pid):
    st, cat = c.jget("/api/catalogue")
    assert st == 200
    return cat, next(m for m in cat["models"] if m["model_id"] == pid)


# ---------------------------------------------------------------- S4: special categories through the core
def test_special_from_the_core_with_reasons(served, lens):
    app, rec, c = served
    chat = _save(lens, "https://gw.example.com/v1", "a/b:free", [_keyless_answered()])
    listing = gfix.seed_keyless(lens, "https://open.example.com/v1", None, auth="public listing")
    plain = _save(lens, "https://plain.example.com/v1", "m")
    cat, row = _row(c, chat.id)
    import modellens.plugin_api as plugin_api
    core = lambda pid: {x["id"]: x["reason"] for x in plugin_api.special_categories(lens.store.get(pid))}  # noqa: E731
    assert row["special"] == ["nokey_chat"]
    assert row["special_why"] == core(chat.id) and "2026-12-08" in row["special_why"]["nokey_chat"]
    _, lrow = _row(c, listing.id)
    assert "nokey_listing" in lrow["special"] and lrow["special_why"] == core(listing.id)
    _, prow = _row(c, plain.id)
    assert "special" not in prow and "special_why" not in prow
    ids = [x["id"] for x in cat["special"]]
    assert ids[:4] == ["nokey_media", "nokey_chat", "nokey_listing", "free"]
    # "Anonymous" (no credentials at all) is kept apart from "Free" (no cost)
    labels = {x["id"]: x["label"] for x in cat["special"]}
    # only "Free" and "Anonymous" are shown; nokey_listing stays in the data, never a filter option (specialcat.js)
    core_labels = {x["id"]: x["label"] for x in plugin_api.special_categories(lens.store.get(chat.id))}
    assert labels["nokey_chat"] == core_labels["nokey_chat"] == "Anonymous" and labels["free"] == "Free"
    assert labels["nokey_media"] == labels["nokey_chat"]          # the GUI shows media-capable anonymous ones as Anonymous
    for v in labels.values():
        assert not re.search(r"unauth|chat without a key|measured without a key", v, re.I), v
    assert "free" not in labels["nokey_chat"].lower() and "free" not in labels["nokey_media"].lower()
    assert rec.captures == [] and rec.started == []


def test_special_equals_plugin_api(served, lens):
    """AT8: `plugin_api.special_categories` equals the GUI's server reply (ids and reasons)."""
    import modellens.plugin_api as plugin_api
    app, rec, c = served
    p = _save(lens, "https://gw.example.com/v1", "a/b:free",
              [_keyless_answered(), _ev("deployment.media_support", {"image-in": {"status": "supported"}}, "probe:media")])
    _, row = _row(c, p.id)
    want = plugin_api.special_categories(lens.store.get(p.id))
    assert row["special"] == [x["id"] for x in want]
    assert row["special_why"] == {x["id"]: x["reason"] for x in want}


def test_special_follows_a_changed_profile(served, lens):
    app, rec, c = served
    p = _save(lens, "https://gw.example.com/v1", "a/b")
    _, row = _row(c, p.id)
    assert "special" not in row
    prof = lens.store.get(p.id)
    prof.evidence.append(_keyless_answered())
    from modellens.refine import rebuild
    lens.store.save(rebuild(prof) or prof)
    _, row = _row(c, p.id)
    assert row["special"] == ["nokey_chat"]


def test_an_older_core_keeps_the_old_rule(served, lens, monkeypatch):
    import modellens.plugin_api as plugin_api
    monkeypatch.delattr(plugin_api, "special_categories")
    monkeypatch.delattr(plugin_api, "profile_inputs")
    app, rec, c = served
    p = _save(lens, "https://gw.example.com/v1", "a/b", [_keyless_answered()])
    _, row = _row(c, p.id)
    assert "special" not in row and "inputs" not in row          # the old rule knows no measured keyless chat
    st, doc = c.jget(f"/api/model/{p.id}")
    assert st == 200 and "inputs" not in doc


# ---------------------------------------------------------------- S5: inputs
def test_inputs_on_the_row_and_the_model_reply(served, lens):
    app, rec, c = served
    p = _save(lens, "https://gw.example.com/v1", "a/b",
              [_ev("deployment.media_support", {"image-in": {"status": "supported"}, "audio-in": {"status": "refused"}},
                   "probe:media"),
               _ev("deployment.reply_models", {"replies": 2, "models": [{"model": "a/b", "provider": None, "count": 2}]},
                   "measure:replies", 0.8)])
    want = [{"kind": "text", "state": "yes", "source": "chat"}, {"kind": "image", "state": "yes", "source": "measured"},
            {"kind": "audio", "state": "no", "source": "measured"}]
    _, row = _row(c, p.id)
    assert row["inputs"] == want
    st, doc = c.jget(f"/api/model/{p.id}")
    assert st == 200 and doc["inputs"] == want
    f = _save(lens, "/models/x", kind="file")
    _, frow = _row(c, f.id)
    assert "inputs" not in frow                  # nothing known: no key
    st, doc = c.jget(f"/api/model/{f.id}")
    assert doc["inputs"] == []


# ---------------------------------------------------------------- S4: the Endpoints read
def test_endpoints_carry_saved_counts_and_saved_endpoints(served, lens):
    app, rec, c = served
    _save(lens, "https://api.anthropic.com/v1", "claude-a", style="anthropic")
    _save(lens, "https://API.anthropic.com:443/v1/", "claude-b", style="anthropic")     # the same key, another spelling
    _save(lens, "https://mine.example.com/v1", "m1")
    _save(lens, "https://mine.example.com/v1", "m2")
    _save(lens, "/models/local", kind="file")
    st, doc = c.jget("/api/reads/endpoints")
    assert st == 200
    rows = {r["name"]: r for r in doc["endpoints"]}
    assert rows["anthropic"]["saved"] == 2
    assert rows["anthropic"]["location_key"] == "https://api.anthropic.com/v1"
    assert rows["zai-anth"]["saved"] == 0
    se = doc["saved_endpoints"]
    assert se == [{"location": "https://mine.example.com/v1", "location_key": "https://mine.example.com/v1", "saved": 2,
                   "suggest": {"name": "mine-example", "api_style": "openai", "auth": "bearer", "problem": None}}]
    assert rec.captures == [["endpoints", "--json"]]


def test_endpoints_without_the_accessor_have_no_counts(served, lens, monkeypatch):
    import modellens.plugin_api as plugin_api
    monkeypatch.delattr(plugin_api, "endpoint_saved_counts")
    app, rec, c = served
    _save(lens, "https://api.anthropic.com/v1", "claude-a", style="anthropic")
    st, doc = c.jget("/api/reads/endpoints")
    assert st == 200 and "saved" not in doc["endpoints"][0] and "saved_endpoints" not in doc


# ---------------------------------------------------------------- the new CLI options
@pytest.mark.parametrize("route", ["/api/run", "/api/plan"])
def test_drift_no_chat_check_refused(served, route):
    app, rec, c = served
    st, doc = c.jpost(route, {"path": ["drift"], "values": {"all_profiles": True, "no_chat_check": True}})
    assert st == 403, doc
    assert "terminal" in doc["error"]
    assert rec.started == [] and rec.captures == []


def test_drift_form_still_builds():
    from mll_gui import introspect
    rules = introspect.REFUSED_PARAMS[("drift",)]
    assert rules["no_chat_check"] == introspect.EVERY_REASON
    assert ("probe",) not in introspect.REFUSED_PARAMS or "chat_check" not in introspect.REFUSED_PARAMS[("probe",)]


# ---------------------------------------------------------------- static
def test_svg_builder_moved_to_core_and_no_timers():
    core = (STATIC / "core.js").read_text()
    eps = (STATIC / "endpoints.js").read_text()
    assert "function svgEl(" in core and "svgEl," in core
    assert "function svgEl(" not in eps and "createElementNS" not in eps and "M.svgEl" in eps
    for name in ("core.js", "catalogue.js", "specialcat.js", "free.js", "endpoints.js", "watchlist.js", "map.js",
                 "tab_overview.js", "workspace.js"):
        js = (STATIC / name).read_text()
        assert not re.search(r"setTimeout|setInterval|requestAnimationFrame|innerHTML|outerHTML|insertAdjacentHTML", js), name


def test_no_verdict_word_in_new_strings():
    for name in ("core.js", "specialcat.js", "free.js"):
        js = (STATIC / name).read_text()
        new = re.sub(r"//.*$", "", js[js.find("0.35.0"):], flags=re.M) if "0.35.0" in js else ""
        assert new, name
        assert not re.search(r"verdict|rogue|malicious|fraud", new, re.I), name


def test_no_new_static_file():
    from mll_gui import server
    names = {p.name for p in STATIC.iterdir() if p.suffix == ".js"}
    assert names == set(server.SCRIPTS) | set(server.HEAD_SCRIPTS)


def test_requires_modellens_0_54_0():          # 0.36.0: core 0.56.0 (import aimap --expect-sha256)
    assert '"modellens>=0.60.0"' in (ROOT / "pyproject.toml").read_text()


def test_changelog_and_readme():
    # REL dates the section: either form passes (a pin on "Unreleased" blocked the 0.54.0 dry run)
    assert re.search(r"^## \[0\.35\.0\] - (Unreleased|\d{4}-\d{2}-\d{2})$", (ROOT / "CHANGELOG.md").read_text(), re.M)
    readme = (ROOT / "README.md").read_text()
    assert "Saved models" in readme and "Anonymous models" in readme and "Free models" in readme and "Input:" in readme
