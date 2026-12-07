# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.34.2 (core 0.53.0, plan): `drift --every` (a process that runs until
Ctrl-C), `--notify`, `--notify-required` and `--schedules` are refused on run, plan and confirm (403); `alerts remove`
and `notify test` are excluded; `alerts list|show` and `notify list` run as plain local commands."""
import pytest

DRIFT_REFUSED = [{"every": "6h"}, {"notify": ["ops"]}, {"notify_required": True}, {"schedules": True}]


@pytest.fixture
def served(lens):
    import gfix
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


@pytest.mark.parametrize("route", ["/api/run", "/api/plan"])
@pytest.mark.parametrize("extra", DRIFT_REFUSED)
def test_drift_every_and_notify_refused(served, route, extra):
    app, rec, c = served
    st, doc = c.jpost(route, {"path": ["drift"], "values": {"all_profiles": True, **extra}})
    assert st == 403, doc
    assert "terminal" in doc["error"]
    assert rec.started == [] and rec.captures == []


@pytest.mark.parametrize("opts", [["--all", "--every=6h"], ["--all", "--notify=ops"], ["--all", "--notify-required"],
                                  ["--schedules"]])
def test_confirm_refuses_a_stored_argv(served, opts):
    from mll_gui import argv
    app, rec, c = served
    b = argv.Built(path=["drift"], opts=list(opts), positionals=[], model_ids=[])
    tok = app.flows.plans.issue({"built": b, "path": ["drift"], "doc": {"plan_only": True, "targets": []}})
    st, doc = c.jpost("/api/confirm", {"token": tok})
    assert st == 403, doc
    assert rec.started == [] and rec.captures == []


@pytest.mark.parametrize("path", [["alerts", "remove"], ["notify", "test"]])
@pytest.mark.parametrize("route", ["/api/run", "/api/plan"])
def test_excluded_subcommands(served, path, route):
    app, rec, c = served
    st, doc = c.jpost(route, {"path": path, "values": {}})
    assert st == 403, doc
    assert rec.started == []


def test_local_commands_still_run(served):
    from mll_gui import introspect
    app, rec, c = served
    for path in (["alerts", "list"], ["alerts", "show"], ["notify", "list"]):
        assert introspect.route_of(introspect.find(app.tree, path)) == "run"
    st, doc = c.jpost("/api/run", {"path": ["alerts", "list"], "values": {}})
    assert st == 200, doc
    st, doc = c.jpost("/api/run", {"path": ["notify", "list"], "values": {}})
    assert st == 200, doc


def test_refused_params_table():
    from mll_gui import introspect
    rules = introspect.REFUSED_PARAMS[("drift",)]
    assert set(rules) == {"every", "notify", "notify_required", "schedules", "no_chat_check"}   # 0.35.0: no_chat_check
    assert ("alerts", "remove") in introspect.EXCLUDED_SUB and ("notify", "test") in introspect.EXCLUDED_SUB


# ------------------------------------------------------------------ G3–G7 (addenda G3, G4–G6, G7)
def test_served_contextmenu_records_the_owner_decision(served):
    """AT-G3: the 2026-11-29 sentence is no longer served unqualified; the 2026-12-07 decision is recorded."""
    app, rec, c = served
    st, _, body = c.get("/contextmenu.js")
    assert st == 200
    text = body.decode() if isinstance(body, bytes) else body
    i = text.index("Nothing in a menu sends a request by itself")
    assert text[i:].startswith("Nothing in a menu sends a request by itself while Plan first is on")
    assert "Owner decision 2026-12-07" in text and "Removal always keeps its dry run" in text


def test_served_map_and_keys_carry_the_new_keys(served):
    """AT-G4–G7: map.js serves the p/h keys, the help listener and the key table; keys.js the Map-view keys."""
    app, rec, c = served
    st, _, mp = c.get("/map.js")
    assert st == 200
    mp = mp.decode() if isinstance(mp, bytes) else mp
    for s in ('const KEY_TABLE = [', 'document.addEventListener("keydown", helpKeys, true)', 'function probeSelected()',
              '"Everywhere"', '"Menus and console"'):
        assert s in mp, s
    assert "(Owner decision" not in mp                           # no process text on screen
    assert '[["Esc"], "clear the selection"]]],' not in mp      # a single selection is never cleared by Esc (G7.1)
    st, _, ks = c.get("/keys.js")
    ks = ks.decode() if isinstance(ks, bytes) else ks
    assert 'const MAP_KEYS = { p: "mapProbe", h: "mapHelp", "?": "mapHelp" }' in ks


def test_readme_says_menus_panel_and_keys_follow_plan_first():
    from pathlib import Path
    from mll_gui import server
    text = (Path(server.__file__).parent.parent / "README.md").read_text()
    assert "menus, the Map side panel, the Map keys and the multi-select follow the switch" in text
    assert "`p` probes the selected model" in text and "`h`" in text
