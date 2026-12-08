# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.12.0: AT7 inline editing through `/api/run` with the real `mll` subprocess (`refine
MODEL_ID --set F=V`, then `--unset F`; a `security.*` field locked with the core's reason and its run refused; refine is
a local `run` command, never a plan: a busy slot answers 409 and the page says so in plain words);
+ nit n2: map.js's `svg` attribute objects never carry `href`, `xlink:href`, `style` or a string-valued
`on*` key, its other `setAttribute` calls name fixed attributes only, and the five new or rebuilt scripts stay under the
static bans and the script allow-list; the version floor."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import pytest

import gfix
from test_static import FORBIDDEN

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "mll_gui" / "static"
PID = "abcdef012345"
NEW_SCRIPTS = ("contextmenu.js", "map.js", "specialcat.js", "tab_chat.js", "tab_overview.js")


# ---------------------------------------------------------------------------------------------- AT7 inline editing
def seed(lens):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m", api_style="openai"),
                      [Evidence(field="identity.vendor", value="measured-vendor", confidence=0.6, source="endpoint:header:x"),
                       Evidence(field="security.pickle", value="unsafe opcode", confidence=0.9, source="file:pickle_safe")])
    p.id = PID
    return lens.store.save(p)


@pytest.fixture
def real(lens, tmp_path):
    """A served App whose job slot runs the real `mll` (this interpreter) on the test's catalogue and home."""
    from mll_gui import jobs
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
    env.update({"MODELLENS_HOME": str(tmp_path / "home"), "MODELLENS_DB": os.path.abspath(str(lens.store.path)),
                "MODELLENS_PLUGINS": "none"})
    runner = jobs.Runner(env=env, cwd=str(tmp_path), capture_timeout=60)
    app, srv, c = gfix.serve(lens, runner, tree=gfix.real_tree())
    yield app, c
    gfix.stop(srv)


def run_refine(c, values):
    st, doc = c.jpost("/api/run", {"path": ["refine"], "values": values})
    assert st == 200, doc
    since, lines = 0, []
    for _ in range(20):                           # each turn is the job's own long-poll (wait=25), never a sleep
        st, j = c.jget(f"/api/jobs/{doc['job']}?since={since}&wait=25")
        assert st == 200
        lines += j["lines"]
        since = j["next"]
        if j["done"]:
            return j["exit"], lines
    raise AssertionError("the job did not end")


def field(c, name):
    st, d = c.jget(f"/api/model/{PID}")
    assert st == 200
    return next(f for f in d["fields"] if f["field"] == name)


def test_at7_refine_is_a_local_run_command_never_a_plan():
    from mll_gui import introspect
    cmd = next(c for g in gfix.real_tree() for c in g["commands"] if c["path"] == ["refine"])
    assert cmd["sends_requests"] is False and introspect.route_of(cmd) == "run"
    names = {p["name"] for p in cmd["params"]}
    assert {"sets", "unsets"} <= names
    assert not names & {"guardrail_level", "threshold", "auth_header", "route_pref", "plan_only"}


def test_at7_set_then_unset_through_api_run(real, lens):
    app, c = real
    seed(lens)
    f = field(c, "identity.vendor")
    assert f["value"] == "measured-vendor" and f["user"] is False and f["editable"] is True
    code, lines = run_refine(c, {"pid": PID, "sets": ['identity.vendor="Corrected"']})
    assert code == 0, lines
    f = field(c, "identity.vendor")
    assert f["value"] == "Corrected" and f["user"] is True
    code, lines = run_refine(c, {"pid": PID, "unsets": ["identity.vendor"]})
    assert code == 0, lines
    f = field(c, "identity.vendor")
    assert f["value"] == "measured-vendor" and f["user"] is False


def test_at7_security_field_locked_and_its_run_refused(real, lens):
    app, c = real
    seed(lens)
    before = lens.store.get(PID).model_dump_json() if hasattr(lens.store.get(PID), "model_dump_json") else None
    f = field(c, "security.pickle")
    assert f["editable"] is False and f["locked"] == "a measurement no user correction overrides"
    code, lines = run_refine(c, {"pid": PID, "sets": ["security.pickle=fine"]})
    assert code == 2
    assert any("security" in ln["t"] for ln in lines if ln["s"] == "err")
    f = field(c, "security.pickle")
    assert f["value"] == "unsafe opcode" and f["user"] is False
    if before is not None:
        assert lens.store.get(PID).model_dump_json() == before


def test_at7_m4_busy_slot_409_and_the_overview_says_so_plainly(lens):
    rec = gfix.Recorder()
    rec.hold = True
    app, srv, c = gfix.serve(lens, rec, tree=gfix.real_tree())
    try:
        seed(lens)
        st, doc = c.jpost("/api/run", {"path": ["list"], "values": {}})
        assert st == 200
        st, doc2 = c.jpost("/api/run", {"path": ["refine"], "values": {"pid": PID, "sets": ['identity.vendor="X"']}})
        assert st == 409 and "a job is running" in doc2["error"]
        rec.release()
    finally:
        gfix.stop(srv)
    assert rec.started == [["list"]]                 # the correction never started
    js = (STATIC / "tab_overview.js").read_text()
    assert "refineError(r.status, r.data)" in js     # the page's wording for it: tests/js/v0120.test.js


# ---------------------------------------------------------------------------------------------- m5 + n2 static checks
def _skip_string(s, i):
    q = s[i]
    i += 1
    while s[i] != q:
        i += 2 if s[i] == "\\" else 1
    return i + 1


def _object_at(s, i):
    """The object literal starting at s[i] == '{', as text (strings and nesting respected)."""
    depth, j = 0, i
    while True:
        ch = s[j]
        if ch in "\"'`":
            j = _skip_string(s, j)
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
            if depth == 0:
                return s[i:j + 1]
        j += 1


def _top_level_entries(obj):
    """[(key, value text)] of an object literal's top level."""
    body, out, depth, start, j = obj[1:-1], [], 0, 0, 0
    parts = []
    while j < len(body):
        ch = body[j]
        if ch in "\"'`":
            j = _skip_string(body, j)
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(body[start:j])
            start = j + 1
        j += 1
    parts.append(body[start:])
    for part in parts:
        m = re.match(r'\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z_$][\w$]*))\s*:\s*(.*)$', part, re.S)
        if m:
            out.append((m.group(1) or m.group(2) or m.group(3), m.group(4).strip()))
        elif part.strip():
            out.append((part.strip(), ""))           # shorthand or spread: named as is
    return out


def svg_attribute_objects(js):
    for m in re.finditer(r"\bsvg\(\s*\"[a-zA-Z]+\"\s*,\s*", js):
        i = m.end()
        if js[i] == "{":
            yield _object_at(js, i)


def test_m5_svg_attribute_objects_never_carry_links_styles_or_string_handlers():
    js = (STATIC / "map.js").read_text()
    objs = list(svg_attribute_objects(js))
    assert len(objs) >= 30                           # every svg() call with attributes is seen
    for obj in objs:
        for key, value in _top_level_entries(obj):
            low = key.lower()
            assert low not in ("href", "xlink:href", "style"), (key, obj[:120])
            assert "..." not in key, ("a spread could carry any key", obj[:120])
            if low.startswith("on"):
                assert not re.match(r"[\"'`]", value), ("string-valued handler", key, obj[:120])   # n2: functions are fine


def test_m5_the_n2_rule_itself():
    bad = 'svg("a", { href: "#x" }) svg("g", { onclick: "go()" }) svg("g", { "xlink:href": u }) svg("g", { style: s })'
    keys = [k for o in svg_attribute_objects(bad) for k, _ in _top_level_entries(o)]
    assert keys == ["href", "onclick", "xlink:href", "style"]
    ok = 'svg("g", { class: "node", onclick: () => go(), "data-id": n.id, text: name })'
    assert [k for o in svg_attribute_objects(ok) for k, _ in _top_level_entries(o)] == ["class", "onclick", "data-id", "text"]


def test_m5_map_set_attribute_calls_name_fixed_attributes():
    js = (STATIC / "map.js").read_text()
    names = re.findall(r"\.setAttribute\(([^,]+),", js)
    fixed = {'"aria-pressed"', '"aria-checked"', '"d"', '"r"', '"y"', '"x"', '"width"', '"height"', '"viewBox"', '"stroke-width"',
             '"aria-valuenow"', '"aria-valuemin"', '"aria-valuemax"'}         # 0.27.0: the panel edge's separator values
    assert set(names) - fixed == {"k"}               # the one variable name is svg()'s own loop, checked above
    assert js.count(".setAttribute(k,") == 1


@pytest.mark.parametrize("name", NEW_SCRIPTS)
def test_m5_new_scripts_allow_listed_and_under_the_bans(name):
    from mll_gui import server
    assert name in server.SCRIPTS and server.FILES["/" + name] == (name, "text/javascript; charset=utf-8")
    js = (STATIC / name).read_text()
    for word in FORBIDDEN:
        assert word not in js, (name, word)
    assert "href=" not in js.replace(" ", ""), name
    assert "setAttribute(\"href\"" not in js and ".src =" not in js, name
    # model-derived strings reach the page only through el()/svg()/textContent: no raw element constructors outside them
    assert "document.createElement(" not in js, name


def test_version_floor_and_changelog_heading():
    assert re.search(r'"modellens>=0\.56\.0"', (ROOT / "pyproject.toml").read_text())     # ModelLens.correct, REST refine; 0.35.0: core 0.54.0
    assert "\n## [Unreleased]\n" in (ROOT / "CHANGELOG.md").read_text()
